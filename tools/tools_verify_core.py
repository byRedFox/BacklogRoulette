"""Сверяет новый пакет core/ со старым core.py. Ничего не меняет.

Запуск: python -I tools_verify_core.py <старый core.py> <папка, в которой лежит core/>
Оба варианта собираются заново из исходников (без __pycache__). Проверяется:
- каждое имя старого core.py есть в новом пакете;
- у функций и методов те же инструкции (номера строк и адреса переходов не важны);
- константы те же (множества — по содержимому, пути — с поправкой на новую папку);
- имена, взятые частью пакета из другой части, — тот же объект, что и в той части.
При расхождении показывает первые отличающиеся инструкции.
"""
import dis
import importlib.abc
import importlib.util
import inspect
import os
import re
import sys
import types

sys.dont_write_bytecode = True  # ничего не писать в __pycache__


class FreshLoader(importlib.abc.SourceLoader):
    """Загрузка .py всегда из исходника — без сохранённого байт-кода."""

    def __init__(self, path):
        self.path = path

    def get_filename(self, fullname):
        return self.path

    def get_data(self, path):
        with open(path, "rb") as f:
            return f.read()

    def path_stats(self, path):
        raise OSError  # нет данных о файле → кэш не используется


class FreshFinder(importlib.abc.MetaPathFinder):
    def __init__(self, root):
        self.root = os.path.abspath(root)

    def find_spec(self, fullname, path=None, target=None):
        if fullname != "core" and not fullname.startswith("core."):
            return None
        parts = fullname.split(".")
        base = os.path.join(self.root, *parts)
        if os.path.isdir(base):
            init = os.path.join(base, "__init__.py")
            return importlib.util.spec_from_file_location(fullname, init, loader=FreshLoader(init),
                                                          submodule_search_locations=[base])
        file = base + ".py"
        if os.path.isfile(file):
            return importlib.util.spec_from_file_location(fullname, file, loader=FreshLoader(file))
        return None


def norm_const(value):
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(map(repr, value))))
    if isinstance(value, tuple):
        return tuple(norm_const(v) for v in value)
    if isinstance(value, types.CodeType):
        return ("code", value.co_name)
    return value


def instructions(code):
    """Инструкции без того, что меняется от переноса, а не от смысла:
    - PUSH_NULL: Python 3.14 для имени из `import` (а в частях log и др. берутся через import) собирает вызов
      метода как «взять атрибут + пустое место», а не одной инструкцией — результат тот же;
    - номер первой строки класса (__firstlineno__) — строки сдвинулись;
    - LOAD_SMALL_INT и LOAD_CONST — одно и то же, разница только в величине числа."""
    raw = [ins for ins in dis.get_instructions(code)
           if ins.opname not in ("NOP", "RESUME", "CACHE", "EXTENDED_ARG", "PUSH_NULL")]
    out = []
    for i, ins in enumerate(raw):
        name = "LOAD_CONST" if ins.opname == "LOAD_SMALL_INT" else ins.opname
        nxt = raw[i + 1] if i + 1 < len(raw) else None
        if nxt is not None and nxt.opname == "STORE_NAME" and nxt.argval == "__firstlineno__":
            arg = "<номер строки>"
        elif ins.opcode in dis.hasjrel or ins.opcode in dis.hasjabs:
            arg = None  # адрес перехода может сдвинуться — сверяем только сам переход
        elif ins.opcode in dis.hasconst or ins.opname == "LOAD_SMALL_INT":
            arg = norm_const(ins.argval)
        else:
            arg = ins.argval if isinstance(ins.argval, (str, int, type(None))) else ins.argrepr
        out.append((name, arg))
    return out


def same_code(a, b, where, problems, details):
    ia, ib = instructions(a), instructions(b)
    if ia != ib:
        problems.append(f"{where}: другие инструкции")
        if len(details) < 4:
            first = next((i for i, (x, y) in enumerate(zip(ia, ib)) if x != y), min(len(ia), len(ib)))
            details.append(f"{where}: с инструкции {first}\n    было:  {ia[first:first + 4]}\n"
                           f"    стало: {ib[first:first + 4]}")
        return
    ca = [c for c in a.co_consts if isinstance(c, types.CodeType)]
    cb = [c for c in b.co_consts if isinstance(c, types.CodeType)]
    if len(ca) != len(cb):
        problems.append(f"{where}: другое число вложенных функций")
        return
    for x, y in zip(ca, cb):
        same_code(x, y, f"{where}.{x.co_name}", problems, details)


def same_value(a, b, old_base, new_base):
    if isinstance(a, str) and isinstance(b, str):
        return a.replace(old_base, new_base) == b
    if isinstance(a, re.Pattern):
        return isinstance(b, re.Pattern) and (a.pattern, a.flags) == (b.pattern, b.flags)
    if isinstance(a, (set, frozenset)):
        return isinstance(b, (set, frozenset)) and set(a) == set(b)
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(
            same_value(a[k], b[k], old_base, new_base) for k in a)
    if isinstance(a, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(
            same_value(x, y, old_base, new_base) for x, y in zip(a, b))
    if isinstance(a, (int, float, bool, bytes, type(None))):
        return a == b
    return type(a) is type(b)  # замки, логгер, threading.local и т. п. — сверяем только вид


def main(old_path, new_root):
    sys.stdout.reconfigure(encoding="utf-8")  # вывод в файл — в UTF-8, а не в старой кодировке Windows
    sys.stderr.reconfigure(encoding="utf-8")
    old = types.ModuleType("core_old")
    old.__file__ = os.path.abspath(old_path)
    with open(old_path, encoding="utf-8") as f:
        exec(compile(f.read(), old.__file__, "exec"), vars(old))
    sys.meta_path.insert(0, FreshFinder(new_root))
    import core as new
    if not os.path.dirname(os.path.abspath(new.__file__)).endswith(os.sep + "core"):
        raise SystemExit("ОСТАНОВЛЕНО: загрузился не пакет core/, а " + new.__file__)

    problems, details, checked = [], [], 0
    for name, a in vars(old).items():
        if name.startswith("__") or isinstance(a, types.ModuleType):
            continue
        if (inspect.isclass(a) or inspect.isfunction(a)) and a.__module__ != "core_old":
            continue  # импортированное (Image, ThreadPoolExecutor и т. п.)
        if callable(a) and not (inspect.isclass(a) or inspect.isfunction(a)):
            continue  # встроенные функции из импортов
        if not hasattr(new, name):
            problems.append(f"{name}: нет в новом пакете")
            continue
        b = getattr(new, name)
        checked += 1
        if inspect.isfunction(a):
            if not inspect.isfunction(b):
                problems.append(f"{name}: была функцией")
                continue
            same_code(a.__code__, b.__code__, name, problems, details)
            if not same_value(a.__defaults__, b.__defaults__, old.BASE_DIR, new.BASE_DIR):
                problems.append(f"{name}: другие значения по умолчанию")
        elif inspect.isclass(a):
            if not inspect.isclass(b) or [c.__name__ for c in a.__mro__] != [c.__name__ for c in b.__mro__]:
                problems.append(f"{name}: другой класс или предки")
                continue
            for attr, value in vars(a).items():
                other = vars(b).get(attr)
                if inspect.isfunction(value):
                    if not inspect.isfunction(other):
                        problems.append(f"{name}.{attr}: метода нет")
                    else:
                        same_code(value.__code__, other.__code__, f"{name}.{attr}", problems, details)
                elif not attr.startswith("__") and not same_value(value, other, old.BASE_DIR, new.BASE_DIR):
                    problems.append(f"{name}.{attr}: другое значение")
        elif not same_value(a, b, old.BASE_DIR, new.BASE_DIR):
            problems.append(f"{name}: другое значение ({str(a)[:60]!r} → {str(b)[:60]!r})")

    extra = sorted(n for n in vars(new) if not n.startswith("__")
                   and not isinstance(getattr(new, n), types.ModuleType) and not hasattr(old, n))
    parts = [m for n, m in sorted(sys.modules.items()) if n.startswith("core.")]
    cross = 0
    for part in parts:
        for n, v in vars(part).items():
            if n.startswith("__") or not (inspect.isfunction(v) or inspect.isclass(v)):
                continue
            home = v.__module__
            if home.startswith("core.") and home != part.__name__:
                cross += 1
                if getattr(sys.modules[home], n, None) is not v:
                    problems.append(f"{part.__name__}.{n}: устаревшая ссылка на {home}.{n}")
            if home == part.__name__ and getattr(new, n, v) is not v:
                problems.append(f"core.{n} — не тот объект, что {part.__name__}.{n}")

    print(f"Сверено имён: {checked}, перекрёстных ссылок: {cross}, частей: {len(parts)}")
    print(f"BASE_DIR: старый {old.BASE_DIR!r}, новый {new.BASE_DIR!r}")
    if extra:
        print("Новые имена (их не было в core.py):", ", ".join(extra))
    if problems:
        print(f"НАЙДЕНЫ РАСХОЖДЕНИЯ: {len(problems)}")
        for p in problems[:40]:
            print("  -", p)
        if len(problems) > 40:
            print(f"  … и ещё {len(problems) - 40}")
        print("Подробно:")
        for d in details:
            print("  " + d)
        sys.exit(1)
    print("ВСЁ СОВПАДАЕТ")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
