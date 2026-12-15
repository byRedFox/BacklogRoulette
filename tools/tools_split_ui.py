"""Разбивает MySteamRandomApp.py на пакет ui/ и маленький запускатель — механически, строки переносятся как есть.

Запуск: python -I tools_split_ui.py <MySteamRandomApp.py> <папка_вывода>
Пишет <папка_вывода>/ui/*.py, <папка_вывода>/MySteamRandomApp.py (запускатель) и split_ui_report.txt.
Исходный файл не трогает.

Отличие от разбиения core: классы интерфейса наследуются через границы частей (PortPage(GamePage) и т. п.),
поэтому:
- имена, нужные ПРИ ЗАГРУЗКЕ части (предки классов, значения констант, значения по умолчанию), импортируются в
  начале части; такие зависимости не должны образовывать кольцо — скрипт это проверяет;
- остальные имена из других частей подставляет ui/__init__.py, когда загружены все части (до любого вызова).
Скрипт останавливается с ошибкой, если что-то нельзя перенести безопасно.
"""
import ast
import os
import sys
from collections import defaultdict

PACKAGE = "ui"
# Часть: (описание, диапазоны строк). Узел относится к самому узкому диапазону, в который попадает его первая строка.
MODULES = {
    "_base": ("Общее: заплатки qfluentwidgets, встроенный браузер, версия, Worker, Timing, память картинок.",
              [(24, 417)]),
    "common": ("Уведомления, матовое стекло, окно ожидания, подтверждения, сторож зависаний, предзагрузка обложек.",
               [(418, 974)]),
    "player": ("Музыка: проигрыватель, звуки барабана, значки плеера, мини-плеер.", [(975, 1738)]),
    "reel": ("Барабан с обложками.", [(1739, 1956)]),
    "media": ("Страница игры: картинки, видео, шапка с фоном и логотипом.", [(1957, 2742)]),
    "dialogs": ("Диалоги: добавление и импорт игр, мастер подключения к Steam, SteamGridDB.", [(2743, 4077)]),
    "game_widgets": ("Части страницы игры: трейлер поверх страницы, плашки, спойлеры, достижения.", [(4078, 5059)]),
    "cards": ("Значки и коллекционные карточки Steam.", [(5060, 5839)]),
    "notes": ("Заметки и Скриншоты; Enter подтверждает окна с вопросами.", [(5840, 6645)]),
    "game_page": ("Страница игры.", [(6646, 7450)]),
    "browser": ("Встроенный браузер.", [(7451, 7789)]),
    "backdrops": ("Подложки: «фотоплёнка» рулетки и обложки выделенных игр.", [(7790, 8097)]),
    "home": ("Страница «Рулетка»: фильтры, сбор сведений для фильтров.", [(8098, 8954)]),
    "library": ("Страница «Игры Steam»: список и плитка обложек.", [(8955, 9968)]),
    "steam_web": ("Steam во встроенном браузере: покупки, семейная группа, иллюстрации карточек.", [(9969, 10198)]),
    "music": ("Страница «Саундтреки».", [(10199, 11338)]),
    "settings": ("Страница «Настройки».", [(11339, 12254)]),
    "about": ("Страница «О программе».", [(12255, 12313)]),
    "shop": ("Страница «Найти игры на Plati.Market».", [(12314, 12917)]),
    "port_widgets": ("Общее для портов, дисковых игр, эмуляторов и XBOX: диалоги, кубок, магазин Microsoft, ссылки.",
                     [(12918, 13553)]),
    "port_page": ("Страница порта или дисковой игры.", [(13554, 14425)]),
    "play": ("Запуск игр: снимки экрана, кнопка Share геймпада, время в игре.", [(14426, 14881)]),
    "ports": ("Страницы «Нативные ИИ порты» и «Дисковые игры».", [(14882, 15783)]),
    "suggestions": ("Живой поиск названия и обложка из SteamGridDB.", [(15784, 16011)]),
    "emulators": ("Вкладка «Эмуляторы».", [(16012, 16697)]),
    "xbox": ("Вкладка «Игры XBOX».", [(16698, 16945)]),
    "collections_page": ("Коллекции.", [(16946, 17891)]),
    "logs": ("Страница «Логи».", [(17892, 17968)]),
    "main_window": ("Главное окно, обновление программы, одна копия, запуск.", [(17969, 19240)]),
}
LAUNCHER_LINES = [(1, 23), (19241, 19242)]  # описание, процесс геймпада (до Qt!) и запуск main()
LAUNCHED_OLD = "LAUNCHED = time.monotonic()"
LAUNCHED_NEW = 'LAUNCHED = getattr(sys.modules.get("__main__"), "LAUNCHED", None) or time.monotonic()'


class SplitError(Exception):
    pass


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
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(sub.name)  # def/class внутри try/if на верхнем уровне
            continue
        if isinstance(sub, NESTED):
            continue
        if isinstance(sub, (ast.Import, ast.ImportFrom)):  # import внутри try/if — тоже имя модуля
            names |= {(a.asname or a.name).split(".")[0] for a in sub.names}
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            names.add(sub.id)
        stack.extend(ast.iter_child_nodes(sub))
    return names


def used_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Load, ast.Del))}


def import_time_names(node):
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
    if isinstance(node, (ast.Try, ast.If, ast.For, ast.With)):
        names = set()  # тело выполняется при загрузке, но def внутри — только при вызове
        for child in ast.iter_child_nodes(node):
            names |= import_time_names(child) if isinstance(child, ast.stmt) else used_names(child)
        return names
    return used_names(node)


def node_start(node):
    decorators = getattr(node, "decorator_list", None)
    return min([node.lineno] + [d.lineno for d in decorators]) if decorators else node.lineno


def in_ranges(line, ranges):
    return any(a <= line <= b for a, b in ranges)


def module_for(line):
    hits = sorted((b - a, m) for m, (_, ranges) in MODULES.items() for a, b in ranges if a <= line <= b)
    if not hits or len(hits) > 1 and hits[0][0] == hits[1][0]:
        raise SplitError(f"строка {line}: часть не определена однозначно ({[m for _, m in hits] or 'ни одна'})")
    return hits[0][1]


def wrap(prefix, names, indent="    ", width=116):
    lines, current = [], indent
    for name in names:
        piece = name + ", "
        if len(current) + len(piece) > width:
            lines.append(current.rstrip())
            current = indent
        current += piece
    lines.append(current.rstrip().rstrip(","))
    closing = indent[:-4] + ")"
    return f"{prefix} (\n" + "\n".join(lines) + "\n" + closing


def import_statement(node, wanted):
    """import-строка только с нужными именами (с переносами); None — ничего не нужно."""
    if isinstance(node, ast.Import):
        aliases = [a for a in node.names if (a.asname or a.name).split(".")[0] in wanted]
        if not aliases:
            return None
        return "import " + ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in aliases)
    aliases = [a for a in node.names if (a.asname or a.name) in wanted]
    if not aliases:
        return None
    names = [a.name + (f" as {a.asname}" if a.asname else "") for a in aliases]
    prefix = f"from {'.' * node.level}{node.module or ''} import"
    one = f"{prefix} {', '.join(names)}"
    return one if len(one) <= 116 else wrap(prefix, names)


def topo_order(deps):
    order, state = [], {}

    def visit(m, chain):
        if state.get(m) == "done":
            return
        if state.get(m) == "busy":
            raise SplitError("кольцо зависимостей при загрузке: " + " → ".join(chain + [m]))
        state[m] = "busy"
        for d in sorted(deps.get(m, ())):
            visit(d, chain + [m])
        state[m] = "done"
        order.append(m)

    for m in MODULES:
        visit(m, [])
    return order


def split(src_path, out_dir):
    with open(src_path, encoding="utf-8") as f:
        source = f.read()
    lines = source.splitlines()
    tree = ast.parse(source)
    report = []

    imports, chunks, owner = [], defaultdict(list), {}
    extra_used = defaultdict(set)  # имена, которые появились в тексте после замен (их нет в разборе исходника)
    prev_end = 0
    for node in tree.body:
        start, end = node_start(node), node.end_lineno
        text_lines = lines[prev_end:end]
        prev_end = end
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(node)
            continue
        if any(in_ranges(start, [r]) for r in LAUNCHER_LINES):
            continue  # остаётся в запускателе
        module = module_for(start)
        text = "\n".join(text_lines)
        if LAUNCHED_OLD in text:
            text = text.replace(LAUNCHED_OLD, LAUNCHED_NEW)
            extra_used[module] |= {"sys", "time"}  # новая строка берёт время старта из запускателя через sys
            report.append("LAUNCHED берётся из запускателя (замер запуска — с той же точки)")
        chunks[module].append((node, text))
        for name in defined_names(node):
            if name in owner and owner[name] != module:
                raise SplitError(f"имя {name} определено и в {owner[name]}, и в {module}")
            owner[name] = module

    import_names = defaultdict(list)
    for node in imports:
        for name in defined_names(node):
            import_names[name].append(node)

    rebound = defaultdict(set)
    info = {}
    for module, nodes in chunks.items():
        local = set().union(*(defined_names(n) for n, _ in nodes))
        used = set().union(*(used_names(n) for n, _ in nodes)) | extra_used[module]
        now = set().union(*(import_time_names(n) for n, _ in nodes)) & set(owner)
        for n, _ in nodes:
            for sub in ast.walk(n):
                if isinstance(sub, ast.Global):
                    for g in sub.names:
                        rebound[g].add(module)
                        if owner.get(g) != module:
                            raise SplitError(f"{module}: global {g}, а имя живёт в {owner.get(g)}")
        for risky in ("globals", "vars", "__name__", "__file__"):
            if risky in used:
                report.append(f"ВНИМАНИЕ: {module} использует {risky} — проверить вручную")
        foreign = {n for n in used - local if n in owner}
        now = {n for n in now - local if n in owner}
        if module != "_base":  # _base ни от кого не зависит — его имена всегда обычным импортом в начале
            now |= {n for n in foreign if owner[n] == "_base"}
        info[module] = (local, used, now, foreign)

    for g, mods in rebound.items():  # меняемое через global не должно читаться из других частей
        readers = [m for m, (_, _, _, foreign) in info.items() if g in foreign]
        if readers:
            raise SplitError(f"{g} меняется через global в {mods}, а читается ещё в {readers}")

    deps = {m: {owner[n] for n in info[m][2]} for m in info}
    if deps.get("_base"):
        raise SplitError(f"_base при загрузке зависит от других частей: {deps['_base']}")
    order = topo_order(deps)
    report.append("Порядок загрузки частей: " + " → ".join(order))

    pkg = os.path.join(out_dir, PACKAGE)
    os.makedirs(pkg, exist_ok=True)
    injections = {}
    for module, (description, _r) in MODULES.items():
        nodes = chunks.get(module)
        if not nodes:
            raise SplitError(f"часть {module} пуста — проверьте диапазоны")
        local, used, now, foreign = info[module]
        out = [f'"""{description}\n\nЧасть пакета {PACKAGE} (раньше — один файл MySteamRandomApp.py)."""', ""]
        std = sorted({id(n): n for name in used & set(import_names) if name not in local
                      for n in import_names[name]}.values(), key=lambda n: n.lineno)
        later = defaultdict(list)
        for name in sorted(foreign - now):
            later[owner[name]].append(name)
        if later:
            out.append("from typing import TYPE_CHECKING")
        for n in std:
            statement = import_statement(n, used - local)
            if statement:
                out.append(statement)
        by_owner = defaultdict(list)
        for name in sorted(now):
            by_owner[owner[name]].append(name)
        if by_owner:
            out.append("")
            for other in sorted(by_owner, key=order.index):
                statement = f"from .{other} import {', '.join(by_owner[other])}"
                out.append(statement if len(statement) <= 116 else wrap(f"from .{other} import", by_owner[other]))
        out += ["", "\n".join(t for _, t in nodes).strip("\n"), ""]
        if later:
            out += ["", f"# Имена из других частей {PACKAGE}: их подставляет {PACKAGE}/__init__.py, когда загружены все"
                        " части (части", "# ссылаются друг на друга). Импорт ниже — только для подсказок редактора",
                    "if TYPE_CHECKING:"]
            for other in sorted(later, key=order.index):
                statement = f"    from .{other} import {', '.join(later[other])}"
                out.append(statement if len(statement) <= 116
                           else wrap(f"    from .{other} import", later[other], indent="        "))
            injections[module] = dict(later)
        with open(os.path.join(pkg, module + ".py"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out).rstrip("\n") + "\n")
        report.append(f"{module:17} узлов {len(nodes):4}  при загрузке из {len(by_owner)} частей, "
                      f"подставляется {sum(len(v) for v in later.values()):3}")

    init = [f'"""Интерфейс Backlog Roulette (PySide6 + PySide6-Fluent-Widgets). Раньше — один файл MySteamRandomApp.py.',
            "",
            "Части загружаются по порядку зависимостей; затем каждой части подставляются имена из других частей,",
            "которые ей нужны только при вызове (части ссылаются друг на друга, поэтому обычный импорт не подходит)."
            '"""', "",
            "import importlib", "",
            "_ORDER = (", *[f'    "{m}",' for m in order], ")", "",
            "# часть → {имя: часть, где оно определено}", "_NEEDS = {"]
    for module in order:
        if module in injections:
            pairs = [f'"{n}": "{o}"' for o, names in sorted(injections[module].items()) for n in names]
            init.append(f'    "{module}": {{')
            current = "        "
            for pair in pairs:
                if len(current) + len(pair) + 2 > 116:
                    init.append(current.rstrip())
                    current = "        "
                current += pair + ", "
            init.append(current.rstrip())
            init.append("    },")
    init += ["}", "",
             "_parts = {name: importlib.import_module(f\".{name}\", __name__) for name in _ORDER}",
             "for _part, _needs in _NEEDS.items():",
             "    for _name, _owner in _needs.items():",
             "        setattr(_parts[_part], _name, getattr(_parts[_owner], _name))", "",
             "from .main_window import main  # noqa: E402",
             "from ._base import __version__  # noqa: E402", ""]
    with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(init))

    head = "\n".join(lines[0:23]).rstrip()
    if "--gamepad-share" not in head or "import sys" not in "\n".join(lines[5:20]):
        raise SplitError("начало MySteamRandomApp.py не такое, как ожидалось (описание, import sys, геймпад)")
    launcher = [head.split('"""', 2)[0] + '"""' + head.split('"""', 2)[1] + "\n\nЗапускатель: сам интерфейс — в "
                f"пакете {PACKAGE}/ (раньше был здесь целиком).\n" + '"""', "",
                "import sys", "import time", "",
                "\n".join(lines[18:23]),  # комментарий и проверка --gamepad-share — до загрузки Qt
                "",
                "LAUNCHED = time.monotonic()  # для замера запуска: отсюда начинается загрузка Qt и библиотек", "",
                f"from {PACKAGE} import main  # noqa: E402", "",
                "\n".join(lines[19240:19242]), ""]
    with open(os.path.join(out_dir, "MySteamRandomApp.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(launcher))

    for root, _dirs, files in os.walk(out_dir):
        for name in files:
            if name.endswith(".py"):
                path = os.path.join(root, name)
                with open(path, encoding="utf-8") as f:
                    compile(f.read(), path, "exec")
    report.insert(0, f"MySteamRandomApp.py: {len(lines)} строк → запускатель + {len(MODULES)} частей, всё компилируется")
    with open(os.path.join(out_dir, "split_ui_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    try:
        split(sys.argv[1], sys.argv[2])
    except SplitError as e:
        sys.stdout.reconfigure(encoding="utf-8")
        print("ОСТАНОВЛЕНО:", e)
        sys.exit(1)
