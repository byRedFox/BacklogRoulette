"""Карта core.py для разбиения на модули. Только читает файлы, ничего не меняет.

Запуск: python -I tools_core_map.py <core.py> <MySteamRandomApp.py> <файл отчёта>
"""
import ast
import sys
from collections import defaultdict


def names_defined(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    out = []
    targets = []
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    elif isinstance(node, (ast.Import, ast.ImportFrom)):
        return [(a.asname or a.name).split(".")[0] for a in node.names]
    for t in targets:
        for n in ast.walk(t):
            if isinstance(n, ast.Name):
                out.append(n.id)
    return out


def main(core_path, ui_path, out_path):
    src = open(core_path, encoding="utf-8").read()
    lines = src.splitlines()
    tree = ast.parse(src)
    top = {}  # имя → индекс узла
    for i, node in enumerate(tree.body):
        for name in names_defined(node):
            top.setdefault(name, i)

    rebound = defaultdict(set)  # переменная → функции, которые меняют её через global
    uses = {}  # индекс узла → верхние имена, которые он использует
    for i, node in enumerate(tree.body):
        used = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and n.id in top:
                used.add(n.id)
            elif isinstance(n, ast.Global):
                owner = getattr(node, "name", f"line{node.lineno}")
                for g in n.names:
                    rebound[g].add(owner)
        uses[i] = used

    out = []
    w = out.append
    w(f"core.py: {len(lines)} строк, верхних узлов {len(tree.body)}\n")
    w("== Секции (строки '# ---') ==")
    for no, text in enumerate(lines, 1):
        if text.startswith("# ---"):
            w(f"{no:6}  {text.strip('# -')}")
    w("\n== Верхние узлы: строки, вид, имена, что использует ==")
    for i, node in enumerate(tree.body):
        start = node.lineno
        if getattr(node, "decorator_list", None):
            start = min(d.lineno for d in node.decorator_list)
        kind = type(node).__name__.replace("Def", "").replace("FunctionAsync", "async")
        names = ",".join(names_defined(node)) or "-"
        dep = sorted(u for u in uses[i] if top[u] != i)
        w(f"{start:6}-{node.end_lineno:<6} {kind:10} {names[:60]:60} <- {' '.join(dep)[:400]}")
    w("\n== Меняются через global (имя: кто меняет) ==")
    for g in sorted(rebound):
        w(f"{g}: {', '.join(sorted(rebound[g]))}")

    ui = ast.parse(open(ui_path, encoding="utf-8").read())
    attrs, assigned = defaultdict(int), set()
    for n in ast.walk(ui):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "core":
            attrs[n.attr] += 1
            if isinstance(n.ctx, (ast.Store, ast.Del)):
                assigned.add(n.attr)
    w("\n== Интерфейс ПРИСВАИВАЕТ в core (важно!) ==")
    w(", ".join(sorted(assigned)) or "ничего")
    w("\n== Интерфейс использует из core (имя ×раз) ==")
    w(" ".join(f"{a}×{c}" for a, c in sorted(attrs.items())))
    missing = sorted(a for a in attrs if a not in top)
    w("\n== Используются, но не найдены в core верхнего уровня ==")
    w(", ".join(missing) or "нет")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print("Готово:", out_path, f"({len(out)} строк)")


if __name__ == "__main__":
    main(*sys.argv[1:4])
