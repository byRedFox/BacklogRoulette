"""Подложки: «фотоплёнка» рулетки и обложки выделенных игр.

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

import math
import time
from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget
from qfluentwidgets import isDarkTheme
import core

from ._base import Worker

class FilmBackdrop(QWidget):
    """Фон вкладки «Рулетка»: наклонные ленты «фотоплёнки» из скачанных обложек, соседние едут навстречу.

    Фон размыт и притушен, чтобы барабан поверх него читался чётко. Рисуем его в картинку втрое меньше
    окна и растягиваем: так дешевле, а растяжение само добавляет мягкости.

    Кнопкой «Фон» под барабаном ленты можно остановить или поставить вместо них свою картинку — она идёт
    под то же матовое стекло (MODES)."""

    MODES = ("film", "still", "custom")

    SCALE = 3  # во сколько раз картинка фона меньше окна
    ANGLE = 18  # наклон лент в градусах: верх уходит влево, как «\»
    SPEED = 8  # пикселей маленькой картинки в секунду — на экране втрое больше
    FPS = 30
    STRIPS = 8  # разных лент; если на экран нужно больше — они повторяются
    CORNER = 10  # скругление левого верхнего угла области страниц у окна Fluent

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.strips = []  # QPixmap лент
        self.frame = None  # последний кадр в уменьшенном виде
        self.started = time.monotonic()
        self._building = False
        self._dirty = False  # пока ленты собирались, скачались новые обложки
        self.opacity = 0.0

        self.timer = QTimer(self)
        self.timer.setInterval(1000 // self.FPS)
        self.timer.timeout.connect(self._tick)
        self.fade_anim = QVariantAnimation(self)
        self.fade_anim.setDuration(900)
        self.fade_anim.setStartValue(0.0)
        self.fade_anim.setEndValue(1.0)
        self.fade_anim.valueChanged.connect(self._set_opacity)
        self.custom = None  # своя картинка (уже размытая), когда mode == "custom"
        mode = core.load_settings().get("roulette_backdrop", "film")
        self.mode = "film"
        self.set_mode(mode if mode in self.MODES else "film")

    def set_mode(self, mode):
        """Сменить фон: film — ленты едут, still — стоят, custom — своя картинка. Своей нет — ленты."""
        self.custom = None
        if mode == "custom":
            path = core.roulette_backdrop()
            image = QImage(path) if path else QImage()
            if image.isNull():
                mode = "film"
            else:
                self.custom = QPixmap.fromImage(image)
        self.mode = mode
        self.frame = None
        if mode == "custom":
            if self.opacity == 0.0:
                self.fade_anim.start()
        else:
            self.rebuild_if_empty()
        if mode == "film" and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def _has_picture(self):
        return self.custom is not None if self.mode == "custom" else bool(self.strips)

    def rebuild(self):
        """Собрать ленты заново из обложек на диске — в фоне, окно не подвисает."""
        if self._building:
            self._dirty = True
            return
        self._building = True
        worker = Worker(core.film_strips, self.STRIPS, parent=self)
        worker.finished.connect(self._on_built)
        worker.failed.connect(self._on_build_failed)
        worker.start()

    def rebuild_if_empty(self):
        if not self.strips:
            self.rebuild()

    def _on_built(self, images):
        self._building = False
        had_strips = bool(self.strips)
        self.strips = [QPixmap.fromImage(QImage(image.tobytes("raw", "RGB"), image.width, image.height,
                                                image.width * 3, QImage.Format_RGB888).copy())
                       for image in images]
        if self.strips and not had_strips and self.opacity == 0.0:
            self.fade_anim.start()  # первое появление — плавно
        self.frame = None
        self.update()
        if self._dirty:
            self._dirty = False
            self.rebuild()

    def _on_build_failed(self, message):
        self._building = False
        core.log.warning("Фон рулетки не собрался: %s", message)

    def _set_opacity(self, value):
        self.opacity = value
        self.update()

    def _tick(self):
        if self.mode == "film" and self.strips and not self.window().isMinimized():
            self._render()
            self.update()

    def _render(self):
        w = max(1, math.ceil(self.width() / self.SCALE))
        h = max(1, math.ceil(self.height() / self.SCALE))
        if self.frame is None or self.frame.width() != w or self.frame.height() != h:
            self.frame = QImage(w, h, QImage.Format_RGB32)
        self.frame.fill(QColor(*core.FILM_COLOR))
        if not self._has_picture():
            return
        painter = QPainter(self.frame)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)  # плавный сдвиг на доли пикселя

        if self.mode == "custom":  # своя картинка — на весь кадр, лишнее по краям обрезается
            scale = max(w / self.custom.width(), h / self.custom.height())
            cw, ch = self.custom.width() * scale, self.custom.height() * scale
            painter.drawPixmap(QRectF((w - cw) / 2, (h - ch) / 2, cw, ch), self.custom, QRectF(self.custom.rect()))
        else:
            self._draw_strips(painter, w, h)
        self._draw_wash(painter, w, h)
        painter.end()

    def _draw_strips(self, painter, w, h):
        t = time.monotonic() - self.started if self.mode == "film" else 0.0  # «стоят» — один и тот же кадр
        half = math.hypot(w, h) / 2  # повёрнутые ленты должны закрыть кадр целиком, с углами
        strip_w = self.strips[0].width()
        count = math.ceil(2 * half / strip_w) + 1
        painter.save()
        painter.translate(w / 2, h / 2)
        painter.rotate(-self.ANGLE)
        left = -count * strip_w / 2
        for i in range(count):
            pixmap = self.strips[i % len(self.strips)]
            period = pixmap.height()
            direction = 1 if i % 2 else -1  # соседние ленты едут в разные стороны
            shift = (t * self.SPEED * direction + i * 37) % period
            painter.save()
            painter.translate(left + i * strip_w, -half - period + shift)
            painter.drawTiledPixmap(QRectF(0, 0, strip_w, 2 * half + 2 * period), pixmap)
            painter.restore()
        painter.restore()

    @staticmethod
    def _draw_wash(painter, w, h):
        # Вуаль цвета темы, в центре — плотнее: там барабан
        dark = isDarkTheme()
        wash = QColor(22, 22, 26, 165) if dark else QColor(240, 240, 244, 185)
        painter.fillRect(0, 0, w, h, wash)
        glow = QRadialGradient(QPointF(w / 2, h * 0.52), max(w, h) * 0.55)
        glow.setColorAt(0, QColor(wash.red(), wash.green(), wash.blue(), 70))
        glow.setColorAt(1, QColor(wash.red(), wash.green(), wash.blue(), 0))
        painter.fillRect(0, 0, w, h, glow)

    def paintEvent(self, event):
        if not self._has_picture():
            return
        if self.frame is None or getattr(self, "_frame_dark", None) != isDarkTheme():
            self._frame_dark = isDarkTheme()  # сменили тему — вуаль другого цвета, даже если ленты стоят
            self._render()
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setOpacity(self.opacity)
        corner = QPainterPath()  # скругляем только левый верхний угол, как у самой области страниц
        corner.addRoundedRect(QRectF(0, 0, self.width() + self.CORNER, self.height() + self.CORNER),
                              self.CORNER, self.CORNER)
        painter.setClipPath(corner)
        painter.drawImage(QRectF(0, 0, self.frame.width() * self.SCALE, self.frame.height() * self.SCALE),
                          self.frame)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.frame = None

    def showEvent(self, event):
        super().showEvent(event)
        if self.mode != "custom":
            self.rebuild_if_empty()
        if self.mode == "film":
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()  # на другой вкладке и на странице игры фон не крутим


def pil_pixmap(image):
    """Картинка PIL (RGB) → QPixmap. None → None."""
    if image is None:
        return None
    image = image.convert("RGB")
    qimage = QImage(image.tobytes("raw", "RGB"), image.width, image.height, image.width * 3, QImage.Format_RGB888)
    return QPixmap.fromImage(qimage.copy())


class SelectionBackdrop(QWidget):
    """Подложка вкладки с играми: выделили игру — за списком её обложка под матовым стеклом, как фон рулетки;
    выделили несколько — коллаж из их обложек. Сменили выделение — картинки плавно сменяют друг друга,
    сняли — подложка уходит. Лежит под всем остальным на вкладке и мышь не ловит."""

    DELAY_MS = 160  # выделяют мышью с Shift — собираем, когда перестали щёлкать
    FADE_MS = 450
    CORNER = FilmBackdrop.CORNER
    instances = []  # все подложки — переключатель в «Настройках» включает и выключает их разом

    def __init__(self, host):
        super().__init__(host)
        SelectionBackdrop.instances.append(self)
        self.host = host
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.pixmap = self.old = None
        self.fade = 1.0
        self.names = ()
        self.wanted = ()  # выделенные игры — даже когда подложка выключена, чтобы сразу показать при включении
        self._token = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DELAY_MS)
        self.timer.timeout.connect(self._build)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(self.FADE_MS)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._set_fade)
        host.installEventFilter(self)  # вкладка поменяла размер — подложка тоже
        self.setGeometry(host.rect())
        self.lower()

    def eventFilter(self, obj, event):
        if obj is self.host and event.type() == QEvent.Resize:
            self.setGeometry(self.host.rect())
            self.lower()
        return False

    def set_names(self, names):
        """Названия выделенных игр (обложки ищутся по названию)."""
        self.wanted = tuple(dict.fromkeys(n for n in names if n))[:core.SELECTION_MAX]
        settings = getattr(self.window(), "settings", None) or core.load_settings()  # без чтения с диска
        names = self.wanted if settings.get("selection_backdrop", True) else ()
        if names != self.names:
            self.names = names
            self.timer.start()

    def apply_setting(self):
        """Переключили подложку в «Настройках» — показать или убрать её сразу."""
        self.set_names(self.wanted)

    def refresh(self, name=None):
        """Обложка игры сменилась — если она на подложке, собрать подложку заново."""
        if name is None or name in self.names:
            self.timer.start()

    def _build(self):
        self._token += 1
        token = self._token
        paths = [p for p in (core.find_cover(n) for n in self.names) if p]
        if not paths:
            self._show(None)
            return
        worker = Worker(core.selection_backdrop, paths, parent=self)
        worker.finished.connect(lambda image: token == self._token and self._show(pil_pixmap(image)))
        worker.start()

    def _show(self, pixmap):
        if pixmap is None and self.pixmap is None:
            return
        self.old = self.pixmap if self.fade >= 0.5 else self.old  # уходящая картинка — та, что сейчас видна
        self.pixmap = pixmap
        self.fade = 0.0
        self.anim.stop()
        self.anim.start()

    def _set_fade(self, value):
        self.fade = float(value)
        if self.fade >= 1.0:
            self.old = None
        self.update()

    def _draw(self, painter, pixmap, opacity):
        if pixmap is None or opacity <= 0:
            return
        w, h = self.width(), self.height()
        painter.setOpacity(opacity)
        scale = max(w / pixmap.width(), h / pixmap.height())  # во весь фон, лишнее по краям обрезается
        pw, ph = pixmap.width() * scale, pixmap.height() * scale
        painter.drawPixmap(QRectF((w - pw) / 2, (h - ph) / 2, pw, ph), pixmap, QRectF(pixmap.rect()))
        FilmBackdrop._draw_wash(painter, w, h)  # то же матовое стекло, что у фона рулетки

    def paintEvent(self, event):
        if self.pixmap is None and self.old is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        corner = QPainterPath()  # скругляем только левый верхний угол, как у самой области страниц
        corner.addRoundedRect(QRectF(0, 0, self.width() + self.CORNER, self.height() + self.CORNER),
                              self.CORNER, self.CORNER)
        painter.setClipPath(corner)
        self._draw(painter, self.old, 1.0 - self.fade)
        self._draw(painter, self.pixmap, self.fade)
