"""Разбивает core.py на пакет core/ — механически, строки кода переносятся как есть (с комментариями).

Запуск: python -I tools_split_core.py <core.py> <папка_вывода>
Пишет <папка_вывода>/core/*.py и <папка_вывода>/split_report.txt. Исходный core.py не трогает.

Как устроено:
- каждый верхний узел core.py (функция, класс, константа) попадает в модуль по номеру строки (MODULES);
- комментарии над узлом едут вместе с ним, порядок внутри модуля — как в core.py;
- общее (пути, журнал, настройки, сеть) — в _base.py, его имена импортируются в начале модулей;
- имена из других модулей импортируются В КОНЦЕ модуля: так циклические ссылки между разделами работают —
  к моменту импорта все определения модуля уже есть, а функции берут имена только при вызове;
- core/__init__.py собирает все имена обратно, поэтому `import core` и `core.xxx` работают как раньше.
Скрипт останавливается с ошибкой, если что-то нельзя перенести безопасно.
"""
import ast
import os
import sys
from collections import defaultdict

# Модуль: (описание, диапазоны строк core.py). Узел относится к диапазону по своей первой строке.
MODULES = {
    "_base": ("Общее: пути, константы, журнал, файлы, настройки и ключи, сеть.",
              [(1, 155), (219, 272), (275, 507), (682, 700), (916, 917), (5981, 5981)]),
    "autostart": ("Автозапуск вместе с Windows.", [(156, 218)]),
    "library": ("Список игр Steam (games.json).", [(508, 622)]),
    "covers": ("Обложки: поиск, скачивание, проверка «собрана из шапки», выбор вручную.", [(623, 995)]),
    "steam": ("Steam: свои игры, клиент Steam на ПК, коллекции, поиск в магазине.",
              [(996, 1031), (1217, 1433), (4432, 4459)]),
    "steam_login": ("Вход через Steam (OpenID) и проверка ключей.", [(1032, 1216)]),
    "steam_library": ("Импорт библиотеки: свои игры + семейная группа (protobuf), названия, выбор игр.",
                      [(1434, 1621), (1745, 1983)]),
    "msstore": ("Магазин Microsoft для «Игр XBOX» и кэш карточек магазина.", [(1622, 1744), (8146, 8195)]),
    "details": ("Карточка игры Steam: описание, отзывы, достижения, скриншоты.", [(1984, 2024), (2346, 2842)]),
    "translate": ("Перевод: Google и модуль на этом ПК.", [(2025, 2345)]),
    "artwork": ("Фон и логотип страницы игры, живые фоны, варианты SteamGridDB, оформление XBOX «комбо».",
                [(2843, 3197), (3509, 3666), (8119, 8145)]),
    "backdrops": ("Подложки: коллаж выделенных игр, плитки коллекций, «фотоплёнка» рулетки.",
                  [(3198, 3256), (7538, 7598)]),
    "game_collections": ("Коллекции и список рулетки.", [(3257, 3425)]),
    "phone": ("Экспорт для телефона (формат не менять: его читает Android-версия).", [(3426, 3508)]),
    "soundtracks": ("Саундтреки Steam, картинки магазина Steam, удаление скачанного.",
                    [(3667, 3781), (3976, 4431)]),
    "steam_meta": ("Жанры, год выхода и отзывы игр Steam — для фильтров рулетки.", [(3782, 3975)]),
    "plati": ("Поиск на Plati.Market.", [(4460, 4613)]),
    "ports": ("Порты, дисковые игры и XBOX: списки, поиск в папках, запуск, время в игре, GitHub.",
              [(4614, 4663), (4897, 5210), (5737, 6004), (7291, 7440), (7518, 7537)]),
    "update": ("Обновление программы с GitHub (SHA-256).", [(4664, 4896)]),
    "emulators": ("Эмуляторы и образы игр: консоли, диски, что за игра в образе.", [(5211, 5736)]),
    "notes": ("Заметки и Скриншоты: файлы заметок.", [(6005, 6189)]),
    "screenshots": ("Снимки экрана: клавиша, кнопка Share геймпада, захват окна.", [(6190, 6647)]),
    "cards": ("Значки и коллекционные карточки Steam.", [(6648, 7290)]),
    "wiki": ("Описание дисковой игры из Википедии.", [(7441, 7517)]),
    "trailers": ("Трейлеры из потоков Steam (HLS → mp4).", [(7599, 8033)]),
    "sounds": ("Звуки барабана и затвора.", [(8034, 8118)]),
}
SKIP_LINES = {6868}  # STEAM_OWNED_GAMES_URL = STEAM_OWNED_GAMES_URL — то же значение уже есть в _base
BASE_DIR_OLD = "BASE_DIR = os.path.dirname(os.path.abspath(__file__))"
BASE_DIR_NEW = ("BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))"
                "  # core/ лежит в папке программы")


class SplitError(Exception):
    pass


def defined_names(node):
    """Имена, которые узел определяет на уровне модуля."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(a.asname or a.name).split(".")[0] for a in node.names}
    names = set()
    # Переменные функций, лямбд и выражений вроде {ext for ext in ...} — свои у них, не имена модуля
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
              ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    stack = list(ast.iter_child_nodes(node))
    while stack:
        sub = stack.pop()
        if isinstance(sub, nested):
            continue
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            names.add(sub.id)
        stack.extend(ast.iter_child_nodes(sub))
    return names


def used_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Load, ast.Del))}


def import_time_names(node):
    """Имена, которые нужны уже при загрузке модуля (а не при вызове функции)."""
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


def module_for(line):
    """Модуль по строке. Диапазоны могут быть вложенными (кусок _base внутри «Обложек») — побеждает самый узкий."""
    hits = sorted((b - a, m) for m, (_, ranges) in MODULES.items() for a, b in ranges if a <= line <= b)
    if not hits or len(hits) > 1 and hits[0][0] == hits[1][0]:
        raise SplitError(f"строка {line}: модуль не определён однозначно ({[m for _, m in hits] or 'ни один'})")
    return hits[0][1]


def wrap_names(prefix, names, width=116):
    """`from .x import (a, b, ...)` с переносами строк."""
    lines, current = [], "    "
    for name in names:
        piece = name + ", "
        if len(current) + len(piece) > width:
            lines.append(current.rstrip())
            current = "    "
        current += piece
    lines.append(current.rstrip().rstrip(","))
    return f"{prefix} (\n" + "\n".join(lines) + "\n)"


def split(core_path, out_dir):
    with open(core_path, encoding="utf-8") as f:
        source = f.read()
    lines = source.splitlines()
    tree = ast.parse(source)
    report = []

    imports, chunks = [], defaultdict(list)  # модуль → [(узел, текст)]
    owner = {}  # имя → модуль
    prev_end = 0
    for node in tree.body:
        start, end = node_start(node), node.end_lineno
        text_lines = lines[prev_end:end]  # комментарии над узлом — вместе с ним
        prev_end = end
        if isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) and start == 1:
            continue  # описание core.py — у каждого модуля своё
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(node)
            continue
        if start in SKIP_LINES:
            report.append(f"пропущено (строка {start}): {lines[start - 1].strip()}")
            continue
        module = module_for(start)
        text = "\n".join(text_lines)
        if BASE_DIR_OLD in text:
            if module != "_base":
                raise SplitError("BASE_DIR оказался не в _base")
            text = text.replace(BASE_DIR_OLD, BASE_DIR_NEW)
            report.append("BASE_DIR теперь считается от папки над core/")
        chunks[module].append((node, text))
        for name in defined_names(node):
            if name in owner and owner[name] != module:
                raise SplitError(f"имя {name} определено и в {owner[name]}, и в {module}")
            owner[name] = module

    if BASE_DIR_NEW.split("  #")[0] not in "\n".join(t for _, t in chunks["_base"]):
        raise SplitError("не нашёл строку BASE_DIR для замены")

    import_names = {}
    for node in imports:
        for name in defined_names(node):
            import_names.setdefault(name, []).append(node)

    base_names = {n for n, m in owner.items() if m == "_base"}
    os.makedirs(os.path.join(out_dir, "core"), exist_ok=True)
    exports = {}
    for module, (description, _ranges) in MODULES.items():
        nodes = chunks.get(module, [])
        if not nodes:
            raise SplitError(f"модуль {module} пуст — проверьте диапазоны")
        local = set().union(*(defined_names(n) for n, _ in nodes))
        used = set().union(*(used_names(n) for n, _ in nodes))
        # global — только для своих имён
        for n, _ in nodes:
            for sub in ast.walk(n):
                if isinstance(sub, ast.Global):
                    for g in sub.names:
                        if owner.get(g) != module:
                            raise SplitError(f"{module}: global {g}, а имя живёт в {owner.get(g)}")
        # нужное при загрузке должно быть своим, из _base или из стандартных импортов
        for n, _ in nodes:
            for name in import_time_names(n):
                where = owner.get(name)
                if where and where not in (module, "_base"):
                    raise SplitError(f"{module}, строка {n.lineno}: при загрузке нужно {name} из {where}")
        if "globals" in used or "vars" in used:
            report.append(f"ВНИМАНИЕ: {module} вызывает globals()/vars() — проверить вручную")
        std = sorted({id(node): node for name in used & set(import_names) if name not in local
                      for node in import_names[name]}.values(), key=lambda n: n.lineno)
        foreign = sorted(name for name in used - local if name in owner)
        from_base = [n for n in foreign if owner[n] == "_base" and module != "_base"]
        later = defaultdict(list)
        for name in foreign:
            if owner[name] != "_base":
                later[owner[name]].append(name)
        if module == "_base" and later:  # _base грузится первым у всех — сам он ни от кого не зависит
            raise SplitError(f"_base ссылается на другие части: {dict(later)}")

        out = [f'"""{description}\n\nЧасть пакета core (раньше — один файл core.py)."""', ""]
        out += [lines[n.lineno - 1] for n in std]
        if from_base:
            out += ["", wrap_names("from ._base import", from_base)]
        body = "\n".join(t for _, t in nodes).strip("\n")
        out += ["", body, ""]
        if later:
            out += ["", "# Имена из других частей core — в конце модуля: функции берут их только при вызове,"
                        " а так части", "# могут ссылаться друг на друга"]
            for other in sorted(later):
                out.append(wrap_names(f"from .{other} import", later[other]) + "  # noqa: E402")
        path = os.path.join(out_dir, "core", module + ".py")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out).rstrip("\n") + "\n")
        exports[module] = sorted(local)
        report.append(f"{module:18} узлов {len(nodes):4}  имён {len(local):4}  из других частей "
                      f"{sum(len(v) for v in later.values()):3}  ({', '.join(sorted(later)) or '-'})")

    init = ['"""Логика без интерфейса: список игр, обложки, Steam, настройки.',
            "",
            "Раньше — один файл core.py. Части лежат рядом; здесь все их имена собраны обратно, поэтому",
            '`import core` и `core.xxx` работают как прежде."""', ""]
    for module in MODULES:
        init.append(wrap_names(f"from .{module} import", exports[module]))
    with open(os.path.join(out_dir, "core", "__init__.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(init) + "\n")

    for name in os.listdir(os.path.join(out_dir, "core")):
        if name.endswith(".py"):
            path = os.path.join(out_dir, "core", name)
            with open(path, encoding="utf-8") as f:
                compile(f.read(), path, "exec")
    report.insert(0, f"core.py: {len(lines)} строк → {len(MODULES)} частей + __init__.py, всё компилируется")
    with open(os.path.join(out_dir, "split_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    print("\n".join(report))


if __name__ == "__main__":
    try:
        split(sys.argv[1], sys.argv[2])
    except SplitError as e:
        print("ОСТАНОВЛЕНО:", e)
        sys.exit(1)
