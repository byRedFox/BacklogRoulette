"""Сверяет новый пакет ui/ (и запускатель) со старым MySteamRandomApp.py. Ничего не меняет.

Запуск: python -I tools_verify_ui.py <старый MySteamRandomApp.py> <папка, в которой лежат ui/ и новый запускатель>
                                       <файл отчёта>
Оба варианта собираются заново из исходников. Проверяется:
- каждое имя старого файла есть в одной из частей ui с тем же кодом (инструкции) или значением;
- каждая функция и каждый метод в частях находит все глобальные имена, к которым обращается (не будет NameError);
- подставленные из других частей имена — те же объекты, что в части, где они определены;
- запускатель компилируется и запускает ui.main.
"""
import builtins
import dis
import importlib.abc
import importlib.util
import inspect
import os
import re
import sys
import types

sys.dont_write_bytecode = True
SKIP_VALUES = {"LAUNCHED"}  # время старта — у каждого запуска своё


class FreshLoader(importlib.abc.SourceLoader):
    def __init__(self, path):
        self.path = path

    def get_filename(self, fullname):
        return self.path

    def get_data(self, path):
        with open(path, "rb") as f:
            return f.read()

    def path_stats(self, path):
        raise OSError


class FreshFinder(importlib.abc.MetaPathFinder):
    def __init__(self, root, package):
        self.root, self.package = os.path.abspath(root), package

    def find_spec(self, fullname, path=None, target=None):
        if fullname != self.package and not fullname.startswith(self.package + "."):
            return None
        base = os.path.join(self.root, *fullname.split("."))
        if os.path.isdir(base):
            init = os.path.join(base, "__init__.py")
            return importlib.util.spec_from_file_location(fullname, init, loader=FreshLoader(init),
                                                          submodule_search_locations=[base])
        if os.path.isfile(base + ".py"):
            return importlib.util.spec_from_file_location(fullname, base + ".py", loader=FreshLoader(base + ".py"))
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
    raw = [i for i in dis.get_instructions(code)
           if i.opname not in ("NOP", "RESUME", "CACHE", "EXTENDED_ARG", "PUSH_NULL")]
    out = []
    for k, ins in enumerate(raw):
        name = "LOAD_CONST" if ins.opname == "LOAD_SMALL_INT" else ins.opname
        nxt = raw[k + 1] if k + 1 < len(raw) else None
        if nxt is not None and nxt.opname == "STORE_NAME" and nxt.argval == "__firstlineno__":
            arg = "<номер строки>"
        elif ins.opcode in dis.hasjrel or ins.opcode in dis.hasjabs:
            arg = None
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
        if len(details) < 6:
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


def same_value(a, b):
    if isinstance(a, re.Pattern):
        return isinstance(b, re.Pattern) and (a.pattern, a.flags) == (b.pattern, b.flags)
    if isinstance(a, (set, frozenset)):
        return isinstance(b, (set, frozenset)) and set(a) == set(b)
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    if isinstance(a, (str, int, float, bool, bytes, type(None))):
        return a == b
    return type(a).__name__ == type(b).__name__


def global_names(code):
    """Глобальные имена, которые читает код (и вложенные функции)."""
    names = {i.argval for i in dis.get_instructions(code) if i.opname in ("LOAD_GLOBAL", "LOAD_NAME")}
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            names |= global_names(c)
    return names


def main(old_path, new_root, out_path):
    log = []
    say = log.append
    app_dir = os.path.dirname(os.path.abspath(old_path))
    sys.path.insert(0, app_dir)  # чтобы нашёлся пакет core рядом с программой

    old = types.ModuleType("msra_old")
    old.__file__ = os.path.abspath(old_path)
    with open(old_path, encoding="utf-8") as f:
        exec(compile(f.read(), old.__file__, "exec"), vars(old))

    sys.meta_path.insert(0, FreshFinder(new_root, "ui"))
    import ui
    parts = {n: m for n, m in sorted(sys.modules.items()) if n.startswith("ui.")}

    def home_of(name):
        """Часть, где имя определено (для функций и классов — по __module__)."""
        for pname, part in parts.items():
            if name in vars(part):
                value = vars(part)[name]
                if inspect.isfunction(value) or inspect.isclass(value):
                    if value.__module__ == pname:
                        return part
                else:
                    return part
        return None

    problems, details, checked = [], [], 0
    for name, a in vars(old).items():
        if name.startswith("__") and name != "__version__" or isinstance(a, types.ModuleType):
            continue
        if (inspect.isclass(a) or inspect.isfunction(a)) and a.__module__ != "msra_old":
            continue  # импортированное
        if callable(a) and not (inspect.isclass(a) or inspect.isfunction(a)):
            continue
        part = home_of(name)
        if part is None:
            problems.append(f"{name}: нет ни в одной части ui")
            continue
        b = vars(part)[name]
        checked += 1
        if name in SKIP_VALUES:
            continue
        if inspect.isfunction(a):
            if not inspect.isfunction(b):
                problems.append(f"{name}: была функцией")
                continue
            same_code(a.__code__, b.__code__, name, problems, details)
            if not same_value(a.__defaults__, b.__defaults__):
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
                elif isinstance(value, (staticmethod, classmethod)):
                    same_code(value.__func__.__code__, other.__func__.__code__, f"{name}.{attr}", problems, details)
                elif isinstance(value, property):
                    for kind in ("fget", "fset"):
                        fa, fb = getattr(value, kind), getattr(other, kind, None)
                        if fa is not None:
                            same_code(fa.__code__, fb.__code__, f"{name}.{attr}.{kind}", problems, details)
                elif not attr.startswith("__") and not same_value(value, other):
                    problems.append(f"{name}.{attr}: другое значение")
        elif not same_value(a, b):
            problems.append(f"{name}: другое значение ({str(a)[:60]!r} → {str(b)[:60]!r})")

    # Каждая функция и метод находит свои глобальные имена; подставленное — тот же объект
    missing, cross = 0, 0
    builtin_names = set(dir(builtins))
    for pname, part in parts.items():
        space = vars(part)
        codes = []
        for name, value in space.items():
            if inspect.isfunction(value) and value.__module__ == pname:
                codes.append((name, value.__code__))
            elif inspect.isclass(value) and value.__module__ == pname:
                for attr, member in vars(value).items():
                    func = member.__func__ if isinstance(member, (staticmethod, classmethod)) else member
                    if inspect.isfunction(func):
                        codes.append((f"{name}.{attr}", func.__code__))
                    elif isinstance(member, property):
                        codes += [(f"{name}.{attr}", f.__code__) for f in (member.fget, member.fset) if f]
        for where, code in codes:
            for g in sorted(global_names(code) - set(space) - builtin_names - {"__class__"}):
                missing += 1
                problems.append(f"{pname}: {where} обращается к {g}, а в части его нет")
        for name, value in space.items():
            if (inspect.isfunction(value) or inspect.isclass(value)) and value.__module__.startswith("ui.") \
                    and value.__module__ != pname:
                cross += 1
                if getattr(sys.modules[value.__module__], name, None) is not value:
                    problems.append(f"{pname}.{name}: не тот объект, что в {value.__module__}")

    launcher = os.path.join(new_root, "MySteamRandomApp.py")
    with open(launcher, encoding="utf-8") as f:
        text = f.read()
    compile(text, launcher, "exec")
    if "from ui import main" not in text or "--gamepad-share" not in text:
        problems.append("запускатель: нет запуска ui.main или проверки --gamepad-share")
    if not callable(getattr(ui, "main", None)) or ui.__version__ != old.__version__:
        problems.append("ui.main или ui.__version__ не те")

    say(f"Сверено имён: {checked}, перекрёстных ссылок: {cross}, частей: {len(parts)}, версия {ui.__version__}")
    say(f"Функций и методов с ненайденными именами: {missing}")
    if problems:
        say(f"НАЙДЕНЫ РАСХОЖДЕНИЯ: {len(problems)}")
        say("\n".join("  - " + p for p in problems[:80]))
        if len(problems) > 80:
            say(f"  … и ещё {len(problems) - 80}")
        say("Подробно:")
        say("\n".join("  " + d for d in details))
    else:
        say("ВСЁ СОВПАДАЕТ")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(log) + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(log[:3]))
    print("Полный отчёт:", out_path)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
