"""Уведомления, матовое стекло, окно ожидания, подтверждения, сторож зависаний, предзагрузка обложек.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import faulthandler
import os
import threading
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QObject, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt,
    QTimer, QVariantAnimation, Signal
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, FluentIcon as FIF, MessageBox, PrimaryPushButton, StrongBodyLabel, TransparentToolButton,
    isDarkTheme, themeColor
)
import core

from ._base import NOTICE_ICONS

class Notice(QWidget):
    """Уведомление в стиле окон программы: карточка по центру окна — значок, заголовок, текст и крестик,
    слева полоска цвета уведомления. Закрывается сама (пока над ней мышь — ждёт), крестиком или щелчком.
    Несколько уведомлений встают столбиком, самое новое — внизу."""

    WIDTH = 460
    MIN_DURATION = 4000  # мс: короче текст не успеть прочитать
    SHADOW = 14  # поля под тень вокруг карточки
    ICON = 20
    MAX_SHOWN = 3
    # Полоска слева: светлая тема, тёмная; у «сведений» — цвет темы
    ACCENTS = {"success": (QColor(15, 123, 15), QColor(108, 203, 95)),
               "warning": (QColor(157, 93, 0), QColor(252, 225, 0)),
               "error": (QColor(196, 43, 28), QColor(255, 153, 164))}

    def __init__(self, kind, host, title, text, duration, action=None):
        super().__init__(host)
        self.kind, self.host, self.closing = kind, host, False
        s = self.SHADOW
        layout = QHBoxLayout(self)
        layout.setContentsMargins(s + 20 + self.ICON + 12, s + 14, s + 8, s + 16)
        layout.setSpacing(8)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        title_label = StrongBodyLabel(title, self)
        title_label.setWordWrap(True)
        texts.addWidget(title_label)
        if text:
            body = BodyLabel(text, self)
            body.setWordWrap(True)
            texts.addWidget(body)
        if action:  # кнопка действия: («Подробнее», функция) — нажали, уведомление закрывается
            label, callback = action
            button = PrimaryPushButton(label, self)
            button.clicked.connect(self.dismiss)
            button.clicked.connect(callback)
            texts.addSpacing(6)
            texts.addWidget(button, 0, Qt.AlignLeft)
        layout.addLayout(texts, 1)
        close = TransparentToolButton(FIF.CLOSE, self)
        close.setFixedSize(28, 28)
        close.setIconSize(QSize(10, 10))
        close.setToolTip("Закрыть")
        close.clicked.connect(self.dismiss)
        layout.addWidget(close, 0, Qt.AlignTop)

        width = min(self.WIDTH, max(300, host.width() - 64)) + 2 * s
        height = layout.totalHeightForWidth(width)
        self.resize(width, height if height > 0 else layout.sizeHint().height())

        self.effect = QGraphicsOpacityEffect(self)
        self.effect.setOpacity(0.0)
        self.setGraphicsEffect(self.effect)
        self.fade = QPropertyAnimation(self.effect, b"opacity", self)
        self.fade.setDuration(180)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.duration = max(duration, self.MIN_DURATION) if duration > 0 else 0

        notices = getattr(host, "_notices", None)
        if notices is None:
            notices = host._notices = []
        if not hasattr(host, "_notice_watch"):  # окно поменяло размер — уведомления снова по центру
            host._notice_watch = _NoticeWatch(host)
            host.installEventFilter(host._notice_watch)
        notice_glass(host)  # всё вокруг — под матовым стеклом, чёткое только уведомление
        notices.append(self)
        for old in [n for n in notices if not n.closing][:-self.MAX_SHOWN]:
            old.dismiss()
        arrange_notices(host)
        self.show()
        self.raise_()
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.start()
        if self.duration:
            self.timer.start(self.duration)

    def dismiss(self):
        if self.closing:
            return
        self.closing = True
        self.timer.stop()
        notices = getattr(self.host, "_notices", [])
        if self in notices:
            notices.remove(self)
        if not any(not n.closing for n in notices):  # последнее уведомление — стекло тоже уходит
            glass = getattr(self.host, "_notice_glass", None)
            if glass is not None:
                glass.vanish()
        arrange_notices(self.host)
        self.fade.stop()
        self.fade.setStartValue(self.effect.opacity())
        self.fade.setEndValue(0.0)
        self.fade.finished.connect(self.deleteLater)
        self.fade.start()

    def enterEvent(self, event):
        self.timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.duration and not self.closing:
            self.timer.start(2500)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dismiss()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        s = self.SHADOW
        card = QRectF(self.rect()).adjusted(s, s, -s, -s)
        # Мягкая тень: слои всё шире и прозрачнее, чуть ниже карточки
        painter.setPen(Qt.NoPen)
        for i in range(s, 0, -1):
            painter.setBrush(QColor(0, 0, 0, round(7 * (1 - i / s)) + 1))
            painter.drawRoundedRect(card.adjusted(-i, -i + 3, i, i + 3), 8 + i, 8 + i)
        path = QPainterPath()
        path.addRoundedRect(card, 8, 8)
        painter.fillPath(path, QColor(43, 43, 43) if dark else QColor(255, 255, 255))
        painter.save()
        painter.setClipPath(path)
        accent = self.ACCENTS.get(self.kind)
        painter.fillRect(QRectF(card.left(), card.top(), 4, card.height()),
                         (accent[1] if dark else accent[0]) if accent else themeColor())
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 26) if dark else QColor(0, 0, 0, 22), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        icon = NOTICE_ICONS.get(self.kind, FIF.INFO)
        icon.icon().paint(painter, QRect(round(card.left()) + 20, round(card.top()) + 15, self.ICON, self.ICON))


class _NoticeWatch(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            arrange_notices(obj)
        return False


def arrange_notices(host):
    """Уведомления — столбиком по центру окна (тени соседних карточек заходят друг на друга)."""
    notices = [n for n in getattr(host, "_notices", []) if not n.closing]
    if not notices:
        return
    overlap = Notice.SHADOW * 2 - 10
    total = sum(n.height() for n in notices) - overlap * (len(notices) - 1)
    top = max(0, (host.height() - total) // 2)
    for notice in notices:
        notice.move((host.width() - notice.width()) // 2, top)
        notice.raise_()
        top += notice.height() - overlap


NOTICE_QUEUE = 5  # сколько уведомлений ждут, пока окно в трее


def notify(kind, window, title, text="", duration=3500, action=None):
    """Уведомление по центру окна, в общем стиле программы: kind = success | info | warning | error.
    action = (подпись, функция) — кнопка в уведомлении.

    Открыто окно поверх программы («Добавить игру», вопрос) — уведомление встаёт поверх него, а не прячется сзади.

    Окно спрятано в трей — уведомление никто не увидит, а стекло и карточка на спрятанном окне могут мигнуть
    поверх игры. Поэтому ошибки и предупреждения ждут, пока окно откроют (не больше NOTICE_QUEUE), остальное — в лог.
    """
    host = window.window() if window is not None else None
    if host is not None and not host.isVisible():
        deferred = getattr(host, "_deferred", None)
        waiting = [a for a in deferred or [] if getattr(a, "is_notice", False)]
        later = kind in ("warning", "error") and isinstance(deferred, list) and len(waiting) < NOTICE_QUEUE
        core.log.info("Уведомление «%s»: окно спрятано — %s", title,
                      "покажу, когда его откроют" if later else "только в логе")
        if later:
            def show_later():
                notify(kind, host, title, text, duration, action)
            show_later.is_notice = True
            deferred.append(show_later)
        return
    modal = QApplication.activeModalWidget()
    if modal is not None and modal.isVisible() and modal.parentWidget() is not None \
            and modal.parentWidget().window() is host:
        host = modal
    if host is not None:
        Notice(kind, host, title, text, duration, action)


# --- Матовое стекло ----------------------------------------------------------
def frosted_snapshot(host):
    """Снимок host, размытый как матовое стекло: картинка уменьшается в несколько шагов и растягивается
    обратно — так размытие получается мягким и быстрым даже на всё окно. Пустой QPixmap — снять не вышло."""
    pixmap = host.grab()
    if pixmap.isNull():
        return pixmap
    image = pixmap.toImage()
    w, h = image.width(), image.height()
    for divider in (4, 12):
        image = image.scaled(max(1, w // divider), max(1, h // divider), Qt.IgnoreAspectRatio,
                             Qt.SmoothTransformation)
    for divider in (4, 1):
        image = image.scaled(max(1, w // divider), max(1, h // divider), Qt.IgnoreAspectRatio,
                             Qt.SmoothTransformation)
    blurred = QPixmap.fromImage(image)
    blurred.setDevicePixelRatio(pixmap.devicePixelRatio())
    return blurred


class FrostedGlass(QWidget):
    """«Матовое стекло» поверх host: его размытый снимок и лёгкая вуаль цвета темы. Чётким остаётся только то,
    что лежит поверх стекла, — уведомление или кружок ожидания. Щелчки под стекло не проходят."""

    FADE_MS = 220
    TINT_DARK, TINT_LIGHT = QColor(14, 14, 18, 120), QColor(250, 250, 252, 130)

    def __init__(self, host):
        # Снимок — до того, как стекло появилось: иначе оно попало бы в собственный снимок. Спрятанное окно (в трее)
        # не снимаем вовсе — его снимок рисует и ещё не готовое стекло, на этом программа падала
        snapshot = frosted_snapshot(host) if host.isVisible() else QPixmap()
        super().__init__(host)
        self.host = host
        self.opacity = 0.0
        self.closing = False
        self.snapshot = snapshot
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setGeometry(host.rect())
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(self.FADE_MS)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)
        self.fade.valueChanged.connect(self._set_opacity)
        self.fade.finished.connect(self._on_faded)
        host.installEventFilter(self)  # окно поменяло размер — стекло тоже
        self.show()
        self.raise_()
        self._animate(1.0)

    def _animate(self, target):
        self.fade.stop()
        self.fade.setStartValue(self.opacity)
        self.fade.setEndValue(float(target))
        self.fade.start()

    def _set_opacity(self, value):
        self.opacity = float(value)
        self.update()

    def _on_faded(self):
        if self.closing:
            self.host.removeEventFilter(self)
            self.deleteLater()

    def vanish(self):
        if self.closing:
            return
        self.closing = True
        self._animate(0.0)

    def eventFilter(self, obj, event):
        if obj is self.host and event.type() == QEvent.Resize:
            self.setGeometry(self.host.rect())  # снимок растянется — он и так размыт
        return False

    def mousePressEvent(self, event):
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setOpacity(self.opacity)
        if not self.snapshot.isNull():
            painter.drawPixmap(self.rect(), self.snapshot)
        painter.fillRect(self.rect(), self.TINT_DARK if isDarkTheme() else self.TINT_LIGHT)


class NoticeGlass(FrostedGlass):
    """Стекло под уведомлениями. Щелчок по стеклу закрывает их все."""

    def mousePressEvent(self, event):
        event.accept()
        for notice in list(getattr(self.host, "_notices", [])):
            notice.dismiss()


def notice_glass(host):
    """Под уведомлением — матовое стекло: одно на все уведомления сразу. Если на окне уже кружок ожидания —
    своё стекло у него есть, уведомление просто встаёт поверх."""
    busy = getattr(host, "_busy", None)
    if busy is not None and not busy.closing:
        return
    glass = getattr(host, "_notice_glass", None)
    if glass is not None and glass.closing:
        try:
            if glass.fade.state() == QAbstractAnimation.Running:  # ещё тает — возвращаем его, а не снимаем заново
                glass.closing = False
                glass._animate(1.0)
        except RuntimeError:
            pass  # уже удалено
    if glass is None or glass.closing:
        host._notice_glass = NoticeGlass(host)
    else:
        glass.raise_()


class BusyOverlay(FrostedGlass):
    """Программа что-то делает в фоне и ничего не показывает (например, после входа в магазин Steam узнаёт
    покупки и семейную группу) — матовое стекло и крутящийся кружок с надписью: что делается и что будет дальше."""

    RADIUS, RING = 22, 4
    TIMEOUT_MS = 120000  # страховка: что-то пошло не так — через две минуты стекло уходит само

    def __init__(self, host, title, text=""):
        super().__init__(host)
        self.title, self.text = title, text
        self._angle = 0
        self.spin_timer = QTimer(self)
        self.spin_timer.setInterval(16)
        self.spin_timer.timeout.connect(self._spin)
        self.spin_timer.start()
        QTimer.singleShot(self.TIMEOUT_MS, self._timeout)
        core.log.info("Ожидание на экране: %s%s", title, f" — {text}" if text else "")

    def set_text(self, title, text=""):
        self.title, self.text = title, text
        self.update()

    def _spin(self):
        self._angle = (self._angle + 6) % 360
        self.update()

    def _timeout(self):
        if not self.closing:
            core.log.warning("Ожидание «%s» длилось дольше %d с — убираю стекло", self.title, self.TIMEOUT_MS // 1000)
            self.vanish()

    def vanish(self):
        if not self.closing:
            core.log.info("Ожидание закончено: %s", self.title)
        super().vanish()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(self.opacity)
        dark = isDarkTheme()
        w, h = self.width(), self.height()
        center = QPointF(w / 2, h / 2 - 30)
        ring = QRectF(center.x() - self.RADIUS, center.y() - self.RADIUS, 2 * self.RADIUS, 2 * self.RADIUS)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 50) if dark else QColor(0, 0, 0, 30), self.RING))
        painter.drawEllipse(ring)
        pen = QPen(themeColor(), self.RING)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawArc(ring, -self._angle * 16, 100 * 16)

        width = min(520, w - 48)
        top = center.y() + self.RADIUS + 20
        title_font = resized_font(self.font(), 4)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(WHITE if dark else QColor(0, 0, 0))
        title_box = QRectF((w - width) / 2, top, width, 400)
        flags = Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap
        used = painter.boundingRect(title_box, flags, self.title)
        painter.drawText(title_box, flags, self.title)
        if self.text:
            painter.setFont(resized_font(self.font(), 1))
            painter.setPen(QColor(255, 255, 255, 200) if dark else QColor(0, 0, 0, 170))
            painter.drawText(QRectF((w - width) / 2, used.bottom() + 8, width, 400), flags, self.text)


def show_busy(window, title, text=""):
    """Матовое стекло с кружком ожидания поверх всего окна. Уже показано — меняется только надпись."""
    host = window.window()
    busy = getattr(host, "_busy", None)
    if busy is not None and not busy.closing:
        busy.set_text(title, text)
        return
    glass = getattr(host, "_notice_glass", None)
    if glass is not None and not glass.closing:
        glass.vanish()  # у кружка своё стекло — двух друг на друге не нужно
    host._busy = BusyOverlay(host, title, text)
    arrange_notices(host)  # уведомления, если есть, — поверх кружка


def hide_busy(window):
    busy = getattr(window.window(), "_busy", None)
    if busy is not None and not busy.closing:
        busy.vanish()


# --- Стекло под окнами поверх программы ----------------------------------------
# Окна поверх программы (вопросы, «Изменить…», импорт, заметки, мастер Steam) раньше закрывали её сплошным
# затемнением. Теперь под окном — то же матовое стекло, что под уведомлениями: размытый снимок программы и вуаль
# цвета темы, а карточка окна полупрозрачная — сквозь неё чуть видно размытое. Снимок делается один раз, когда окно
# открывается; щелчки и перетаскивание окна программы за стекло работают как раньше (стекло их не ловит).
# Прозрачность подобрана на глаз (08.12.2026): в светлой теме белое на белёсом стекле почти не видно — там карточка
# прозрачнее, чем в тёмной.
DIALOG_CARD = {True: "rgba(38, 38, 43, 0.76)", False: "rgba(252, 252, 254, 0.64)"}  # тёмная тема / светлая
# Полоса с кнопками лежит на той же карточке, поэтому у неё не свой фон, а лёгкая тень поверх стекла карточки:
# сквозь неё видно то же размытое, а сама полоса чуть темнее — граница с текстом окна остаётся заметной
DIALOG_BAR = {True: "rgba(0, 0, 0, 0.18)", False: "rgba(0, 0, 0, 0.04)"}


class DialogGlass(QWidget):
    """Размытый снимок программы под окном поверх неё — самый нижний слой этого окна."""

    def __init__(self, dialog, snapshot):
        super().__init__(dialog)
        self.snapshot = snapshot
        self.setAttribute(Qt.WA_TransparentForMouseEvents)  # щелчки — затемнению под ним, как раньше
        self.setGeometry(dialog.rect())
        dialog.installEventFilter(self)  # окно программы поменяло размер — стекло тоже (снимок растянется)
        self.lower()
        self.show()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
        elif event.type() == QEvent.Show:
            glass_button_bar(obj)  # полоса с кнопками появляется уже после основы окна — красим при показе
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.snapshot.isNull():
            painter.drawPixmap(self.rect(), self.snapshot)
        painter.fillRect(self.rect(), FrostedGlass.TINT_DARK if isDarkTheme() else FrostedGlass.TINT_LIGHT)


def glass_dialog(dialog):
    """Окно поверх программы — на матовое стекло. Нечего снять (окно программы спрятано) — остаётся как было."""
    host = dialog.parentWidget()
    if host is None or not host.isVisible() or getattr(dialog, "_glass", None) is not None:
        return
    snapshot = frosted_snapshot(host)  # окно ещё не показано — в снимок не попадает
    if snapshot.isNull():
        return
    dialog._glass = DialogGlass(dialog, snapshot)
    mask = getattr(dialog, "windowMask", None)
    if mask is not None:
        mask.setStyleSheet("background: transparent")  # вместо сплошного затемнения — стекло под ним
    card = getattr(dialog, "widget", None)
    if card is not None:
        card.setStyleSheet(card.styleSheet()
                           + f"\n#centerWidget {{ background-color: {DIALOG_CARD[isDarkTheme()]}; }}")


def glass_button_bar(dialog):
    """Полоса с кнопками внизу окна — тоже стекло. Её цвет задаёт тема Fluent для самой полосы, поэтому правило
    ставится прямо на неё (своё правило виджета главнее темы). Полосу окно создаёт после основы — отсюда вызов
    при показе окна, а не сразу."""
    bar = getattr(dialog, "buttonGroup", None)
    if bar is None or getattr(bar, "_glass_tinted", False):
        return
    bar._glass_tinted = True
    bar.setStyleSheet(bar.styleSheet() + f"\n#buttonGroup {{ background-color: {DIALOG_BAR[isDarkTheme()]}; }}")


try:
    from qfluentwidgets.components.dialog_box.mask_dialog_base import MaskDialogBase as _MaskDialogBase

    _plain_mask_dialog_init = _MaskDialogBase.__init__

    def _glass_mask_dialog_init(self, *args, **kwargs):
        _plain_mask_dialog_init(self, *args, **kwargs)
        try:
            glass_dialog(self)
        except Exception:  # стекло — украшение: не вышло — окно откроется с обычным затемнением
            core.log.exception("Стекло под окном не получилось — оставляю обычное затемнение")

    _MaskDialogBase.__init__ = _glass_mask_dialog_init
except (ImportError, AttributeError):
    pass


def confirm(window, title, text, yes="Да", no="Отмена"):
    box = MessageBox(title, text, window)
    box.yesButton.setText(yes)
    box.cancelButton.setText(no)
    core.log.info("Открыто окно «%s»", title)  # если программа застрянет на окне — это будет видно в логе
    result = bool(box.exec())
    core.log.info("Окно «%s» закрыто: %s", title, "да" if result else "отмена")
    return result


HANG_SECONDS = 15


def install_hang_watchdog(app):
    """Если окно перестанет отвечать дольше HANG_SECONDS, в logs/hang.log запишется, где застряла программа.

    Таймер в главном потоке раз в секунду откладывает запись. Застрял главный поток — таймер не сработал,
    и faulthandler из своего потока сохраняет стеки всех потоков.
    """
    try:
        os.makedirs(core.LOGS_DIR, exist_ok=True)
        hang_file = open(core.HANG_LOG_FILE, "a", encoding="utf-8")  # открыт до выхода из программы
    except OSError:
        return

    def rearm():
        faulthandler.cancel_dump_traceback_later()
        faulthandler.dump_traceback_later(HANG_SECONDS, repeat=False, file=hang_file)

    timer = QTimer(app)
    timer.timeout.connect(rearm)
    timer.start(1000)
    rearm()
    app.hang_watchdog = (timer, hang_file)
    app.aboutToQuit.connect(faulthandler.cancel_dump_traceback_later)


class CoverPrefetcher(QObject):
    """Скачивает недостающие обложки в несколько потоков и сообщает о прогрессе.

    Игры, для которых обложку не нашли, запоминаются в covers_not_found.json,
    чтобы не искать их заново при каждом запуске.
    """

    coverReady = Signal(str)  # название игры, для которой появилась обложка
    progress = Signal(int, int)  # сколько обработано, сколько всего в текущей загрузке
    finished = Signal()

    WORKERS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._pending = []
        self._busy = set()  # названия в очереди или в работе
        self._failed = core.load_not_found()
        self._active = 0
        self._done = self._total = 0

    @property
    def running(self):
        with self._lock:
            return self._active > 0

    def enqueue(self, games, front=False):
        """Ставит в очередь игры без обложек. Возвращает, сколько добавлено."""
        with self._lock:
            new = []
            for game in games:
                name = game["name"]
                if name in self._busy or name in self._failed or core.find_cover(name):
                    continue
                self._busy.add(name)
                new.append(dict(game))  # копия: список могут менять в главном потоке
            if not new:
                return 0
            if self._active == 0:
                self._done = self._total = 0
            self._pending = new + self._pending if front else self._pending + new
            self._total += len(new)
            to_start = self.WORKERS - self._active
            self._active = self.WORKERS
            done, total = self._done, self._total
        for _ in range(to_start):
            threading.Thread(target=self._run, daemon=True).start()
        self.progress.emit(done, total)
        return len(new)

    def clear(self):
        """Очищает очередь и список ненайденных (при очистке библиотеки)."""
        with self._lock:
            for game in self._pending:
                self._busy.discard(game["name"])
            self._pending.clear()
            self._failed.clear()

    def retry(self, games):
        """Повторная попытка для ненайденных — после смены ключа SteamGridDB."""
        with self._lock:
            self._failed.clear()
            core.save_not_found(set())
        return self.enqueue(games)

    def forget(self, name):
        """Игру связали со Steam — обложку для неё ищем заново, уже по номеру в Steam."""
        with self._lock:
            if name not in self._failed:
                return
            self._failed.discard(name)
            try:
                core.save_not_found(self._failed)
            except OSError:
                pass

    def upgrade(self, games):
        """В фоне: обложки, которые Steam собрал из горизонтальной шапки, — заменить настоящими из SteamGridDB.
        Каждая заменённая обложка сразу появляется на барабане (сигнал coverReady)."""
        games = [dict(game) for game in games]  # копия: список могут менять в главном потоке

        def run():
            try:
                core.upgrade_generated_covers(games, core.griddb_key(), self.coverReady.emit)
            except Exception:  # noqa: BLE001 — замена обложек не должна ронять программу
                core.log.exception("Не удалось заменить обложки, собранные Steam")

        threading.Thread(target=run, daemon=True).start()

    def _run(self):
        key = core.griddb_key()
        while True:
            with self._lock:
                if not self._pending:
                    self._active -= 1
                    last = self._active == 0
                    break
                game = self._pending.pop(0)
            name = game["name"]
            try:
                path = core.find_cover(name) or core.download_cover(game, key)[0]
            except Exception:  # noqa: BLE001 — одна неудачная обложка не должна останавливать загрузку
                core.log.exception("Ошибка при скачивании обложки «%s»", name)
                path = None
            with self._lock:
                self._busy.discard(name)
                self._done += 1
                if not path:
                    self._failed.add(name)
                    try:
                        core.save_not_found(self._failed)
                    except OSError:
                        pass
                done, total = self._done, self._total
            if path:
                self.coverReady.emit(name)
            self.progress.emit(done, total)
        if last:
            self.finished.emit()


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .game_widgets import WHITE, resized_font
