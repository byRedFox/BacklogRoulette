"""Карта MySteamRandomApp.py для разбиения интерфейса на модули. Только читает файл, ничего не меняет.

Запуск: python -I tools_ui_map.py <MySteamRandomApp.py> <файл отчёта>
Отчёт пишется сразу в UTF-8 (без перенаправления PowerShell).
"""
import ast
import sys
from collections import defaultdict

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
          ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def defined_names(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(a.asname or a.name).split(".")[0] for a in node.names}
    names, stack = set(), list(ast.iter_child_nodes(node))
    while stack:
        sub = stack.pop()
        if isinstance(sub, NESTED):
            continue
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            names.add(sub.id)
        stack.extend(ast.iter_child_nodes(sub))
    return names


def used_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Load, ast.Del))}


def import_time_names(node):
    """Что нужно уже при загрузке модуля: предки и декораторы классов, атрибуты класса, значения по умолчанию."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        parts = node.decorator_list + node.args.defaults + [d for d in node.args.kw_defaults if d]
        return set().union(*(used_names(p) for p in parts)) if parts else set()
    if isinstance(node, ast.ClassDef):
        names = set()
        for p in node.bases + node.decorator_list + [k.value for k in node.keywords]:
            names |= used_names(p)
        for stmt in node.body:
            names |= import_time_names(stmt)
        return names
    return used_names(node)


def node_start(node):
    decorators = getattr(node, "decorator_list", None)
    return min([node.lineno] + [d.lineno for d in decorators]) if decorators else node.lineno


def main(path, out_path):
    src = open(path, encoding="utf-8").read()
    lines = src.splitlines()
    tree = ast.parse(src)
    owner = {}
    for i, node in enumerate(tree.body):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for name in defined_names(node):
            owner.setdefault(name, i)

    users = defaultdict(set)  # имя → кто его использует
    rows, side_effects, rebound = [], [], defaultdict(set)
    for i, node in enumerate(tree.body):
        start, end = node_start(node), node.end_lineno
        names = sorted(defined_names(node))
        label = ",".join(names) or "-"
        dep = sorted(u for u in used_names(node) if u in owner and owner[u] != i)
        now = sorted(u for u in import_time_names(node) if u in owner and owner[u] != i)
        for u in dep:
            users[u].add(label)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Global):
                for g in sub.names:
                    rebound[g].add(getattr(node, "name", f"строка {start}"))
        kind = type(node).__name__
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign)):
            side_effects.append(f"{start:6}-{end:<6} {kind:8} {lines[start - 1].strip()[:100]}")
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Attribute) for t in node.targets):
            side_effects.append(f"{start:6}-{end:<6} заплатка {lines[start - 1].strip()[:100]}")
        rows.append((start, end, kind, label, dep, now))

    out = [f"{path}: {len(lines)} строк, верхних узлов {len(tree.body)}", ""]
    w = out.append
    w("== Разделы (строки с '# ---' или '# ===') ==")
    for no, text in enumerate(lines, 1):
        if text.startswith(("# ---", "# ===")):
            w(f"{no:6}  {text.strip('#-= ')}")
    w("")
    w("== Самые большие классы ==")
    for start, end, kind, label, _, _ in sorted(rows, key=lambda r: r[0] - r[1])[:40]:
        if kind == "ClassDef":
            w(f"{end - start + 1:6} строк  {start:6}-{end:<6} {label}")
    w("")
    w("== Код верхнего уровня, который что-то делает при загрузке (порядок важен!) ==")
    out.extend(side_effects or ["нет"])
    w("")
    w("== Меняются через global (имя: кто меняет) ==")
    out.extend(f"{g}: {', '.join(sorted(v))}" for g, v in sorted(rebound.items()))
    w("")
    w("== Все узлы: строки, вид, имена | нужно при загрузке | использует | кем используется ==")
    for start, end, kind, label, dep, now in rows:
        kind = {"ClassDef": "class", "FunctionDef": "def", "Assign": "=", "AnnAssign": "=:"}.get(kind, kind)
        who = sorted(set().union(*(users[n] for n in label.split(","))) - {label})
        w(f"{start:6}-{end:<6} {kind:6} {label[:50]}")
        if now:
            w(f"{'':14}при загрузке: {' '.join(now)[:300]}")
        if dep:
            w(f"{'':14}использует:   {' '.join(dep)[:600]}")
        if who:
            w(f"{'':14}кем:          {' '.join(who)[:600]}")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print("Готово:", out_path, f"({len(out)} строк)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
