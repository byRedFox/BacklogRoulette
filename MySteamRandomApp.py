"""Backlog Roulette — рандомайзер «Во что сыграть дальше?» для библиотеки Steam.

Интерфейс в стиле Windows 11 (PySide6 + PySide6-Fluent-Widgets) — в пакете ui/, логика — в пакете core/.
Этот файл только запускает программу (раньше в нём был весь интерфейс). Версия программы — в ui/_base.py.
"""

import sys
import time

# Сборка, запущенная программой с ключом --gamepad-share, — это процесс чтения кнопки Share геймпада, а не окно:
# ни Qt, ни журнала, ни второй копии программы
if __name__ == "__main__" and sys.argv[1:2] == ["--gamepad-share"]:
    import gamepad_share
    sys.exit(gamepad_share.main())

LAUNCHED = time.monotonic()  # для замера запуска: отсюда начинается загрузка Qt и библиотек

from ui import main  # noqa: E402

if __name__ == "__main__":
    main()
