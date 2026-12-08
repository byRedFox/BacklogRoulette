"""Страница «Найти игры на Plati.Market».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from typing import TYPE_CHECKING
import re
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QListView, QListWidgetItem, QSizePolicy, QStyle, QStyledItemDelegate,
    QVBoxLayout, QWidget
)
from qfluentwidgets import (
    CheckBox, ComboBox, FluentIcon as FIF, IndeterminateProgressBar, ListWidget, PrimaryPushButton, PushButton,
    SearchLineEdit, StrongBodyLabel, SubtitleLabel, TitleLabel, isDarkTheme, themeColor
)
import core

from ._base import Worker

# --- Страница «Купить игры» ---------------------------------------------------
class ShopItemDelegate(QStyledItemDelegate):
    """Лот Plati.Market в списке «Найти игры»: картинка, название, крупная цена, продажи, продавец и метки.
    Два вида — строкой во всю ширину (list) и карточкой в сетке (grid), как на сайте площадки."""

    ROW_H = 112
    CARD_W, CARD_H = 216, 318
    THUMB = 84
    PRICE_W = 170

    def __init__(self, page):
        super().__init__(page.list)
        self.page = page
        self.mode = "list"
        self.hover_row = -1
        self.pressed_row = -1

    # Список программы (ListWidget библиотеки интерфейса) сообщает своему рисовальщику, над какой строкой мышь,
    # какую нажали и какие выбраны. Без этих трёх методов он падает при каждом движении мыши
    def setHoverRow(self, row):
        self.hover_row = row

    def setPressedRow(self, row):
        self.pressed_row = row

    def setSelectedRows(self, indexes):
        pass  # выбранный лот видно по option.state — отдельно его хранить не нужно

    def sizeHint(self, option, index):
        if self.mode == "grid":
            return QSize(self.CARD_W, self.CARD_H)
        return QSize(max(200, self.page.list.viewport().width() - 4), self.ROW_H)

    @staticmethod
    def _colors(dark):
        if dark:
            return QColor(255, 255, 255), QColor(255, 255, 255, 165), QColor(255, 255, 255, 14)
        return QColor(0, 0, 0, 228), QColor(0, 0, 0, 150), QColor(0, 0, 0, 10)

    @staticmethod
    def _font(base, pixels=None, bold=False, delta=0):
        """Шрифт от base: ровно pixels пикселей или на delta пунктов крупнее. Шрифты программы бывают заданы
        в пикселях (тогда размера в пунктах у них нет, -1) — их увеличиваем в пикселях."""
        font = QFont(base)
        if pixels:
            font.setPixelSize(pixels)
        elif delta:
            if font.pointSizeF() > 0:
                font.setPointSizeF(font.pointSizeF() + delta)
            elif font.pixelSize() > 0:
                font.setPixelSize(font.pixelSize() + round(delta * 4 / 3))
        font.setBold(bold)
        return font

    def _back(self, painter, rect, dark, selected, hover, back):
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(back)
        painter.drawPath(path)
        if hover or selected:
            painter.setBrush(QColor(255, 255, 255, 12) if dark else QColor(0, 0, 0, 8))
            painter.drawPath(path)
        if selected:
            accent = QColor(themeColor())
            painter.setPen(QPen(accent, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)

    def _thumb(self, painter, rect, item, dark):
        """Картинка лота по центру rect, с подложкой, пока картинка не пришла."""
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(rect, QColor(255, 255, 255, 10) if dark else QColor(0, 0, 0, 8))
        pixmap = self.page.images.get(item["image"])
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            scaled = pixmap.scaled(rect.size().toSize(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            target = QRectF(0, 0, scaled.width(), scaled.height())
            target.moveCenter(rect.center())
            painter.drawPixmap(target.topLeft(), scaled)
        painter.restore()

    def _price(self, item):
        currency = self.page._currency()
        return ShopPage._price_text(item["prices"].get(currency), currency)

    @staticmethod
    def _sold(item):
        return "продажи скрыты" if item["sold"] is None else f"продано {number_text(item['sold'])}"

    def paint(self, painter, option, index):
        item = index.data(Qt.UserRole)
        if not isinstance(item, dict):
            return
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        dark = isDarkTheme()
        text, caption, back = self._colors(dark)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver) or index.row() == self.hover_row
        if self.mode == "grid":
            self._paint_card(painter, option, item, dark, text, caption, back, selected, hover)
        else:
            self._paint_row(painter, option, item, dark, text, caption, back, selected, hover)
        painter.restore()

    def _paint_row(self, painter, option, item, dark, text, caption, back, selected, hover):
        rect = QRectF(option.rect).adjusted(4, 4, -4, -4)
        self._back(painter, rect, dark, selected, hover, back)
        pad = 12
        thumb = QRectF(rect.x() + pad, rect.center().y() - self.THUMB / 2, self.THUMB, self.THUMB)
        self._thumb(painter, thumb, item, dark)
        # Цена — справа, крупно; под ней скидка и продажи
        price_box = QRectF(rect.right() - pad - self.PRICE_W, rect.y() + pad, self.PRICE_W, rect.height() - 2 * pad)
        price_font = self._font(option.font, pixels=22, bold=True)
        painter.setFont(price_font)
        painter.setPen(text)
        price_h = QFontMetrics(price_font).height()
        painter.drawText(QRectF(price_box.x(), price_box.y(), price_box.width(), price_h),
                         Qt.AlignRight | Qt.AlignVCenter, self._price(item))
        small = self._font(option.font)
        painter.setFont(small)
        line = QFontMetrics(small).height()
        y = price_box.y() + price_h + 4
        if item["discount"]:
            painter.setPen(QColor(16, 160, 80) if not dark else QColor(108, 203, 95))
            painter.drawText(QRectF(price_box.x(), y, price_box.width(), line), Qt.AlignRight | Qt.AlignVCenter,
                             f"скидка {item['discount']}%")
            y += line + 2
        painter.setPen(caption)
        painter.drawText(QRectF(price_box.x(), y, price_box.width(), line), Qt.AlignRight | Qt.AlignVCenter,
                         self._sold(item))
        # Середина: название в две строки, продавец с отзывами, метки
        left = thumb.right() + 14
        width = price_box.x() - 16 - left
        name_font = self._font(option.font, bold=True, delta=1)
        name_metrics = QFontMetrics(name_font)
        name = two_lines(item["name"], name_metrics, round(width))
        name_h = name_metrics.lineSpacing() * (name.count("\n") + 1)
        painter.setFont(name_font)
        painter.setPen(text)
        y = rect.y() + pad
        painter.drawText(QRectF(left, y, width, name_h), Qt.AlignLeft | Qt.AlignTop, name)
        painter.setFont(small)
        metrics = QFontMetrics(small)
        y += name_h + 6
        painter.setPen(caption)
        painter.drawText(QRectF(left, y, width, line), Qt.AlignLeft | Qt.AlignVCenter,
                         metrics.elidedText(self.page._seller_text(item), Qt.ElideRight, round(width)))
        y += line + 4
        self._chips(painter, QRectF(left, y, width, line + 6), self.page._labels(item), small, dark)

    def _paint_card(self, painter, option, item, dark, text, caption, back, selected, hover):
        rect = QRectF(option.rect).adjusted(6, 6, -6, -6)
        self._back(painter, rect, dark, selected, hover, back)
        pad = 10
        width = rect.width() - 2 * pad
        thumb = QRectF(rect.x() + pad, rect.y() + pad, width, 128)
        self._thumb(painter, thumb, item, dark)
        y = thumb.bottom() + 8
        name_font = self._font(option.font, bold=True)
        name_metrics = QFontMetrics(name_font)
        painter.setFont(name_font)
        painter.setPen(text)
        name = two_lines(item["name"], name_metrics, round(width))
        name_h = name_metrics.lineSpacing() * 2
        painter.drawText(QRectF(rect.x() + pad, y, width, name_h), Qt.AlignLeft | Qt.AlignTop, name)
        y += name_h + 6
        price_font = self._font(option.font, pixels=24, bold=True)
        price_h = QFontMetrics(price_font).height()
        painter.setFont(price_font)
        painter.drawText(QRectF(rect.x() + pad, y, width, price_h), Qt.AlignLeft | Qt.AlignVCenter, self._price(item))
        small = self._font(option.font)
        line = QFontMetrics(small).height()
        if item["discount"]:
            painter.setFont(small)
            painter.setPen(QColor(16, 160, 80) if not dark else QColor(108, 203, 95))
            painter.drawText(QRectF(rect.x() + pad, y, width, price_h), Qt.AlignRight | Qt.AlignVCenter,
                             f"−{item['discount']}%")
        y += price_h + 4
        painter.setFont(small)
        painter.setPen(caption)
        metrics = QFontMetrics(small)
        painter.drawText(QRectF(rect.x() + pad, y, width, line), Qt.AlignLeft | Qt.AlignVCenter,
                         metrics.elidedText(f"{self._sold(item)} · 👍 {number_text(item['good'])}",
                                            Qt.ElideRight, round(width)))
        y += line + 6
        self._chips(painter, QRectF(rect.x() + pad, y, width, line + 6), self.page._labels(item), small, dark)

    @staticmethod
    def _chips(painter, rect, labels, font, dark):
        """Метки лота — плашками в одну строку; что не влезло, не рисуется."""
        painter.setFont(font)
        metrics = QFontMetrics(font)
        x = rect.x()
        for label in labels:
            w = metrics.horizontalAdvance(label) + 14
            if x + w > rect.right() + 0.5:
                break
            chip = QRectF(x, rect.y(), w, rect.height())
            warn = label == "не игра?"
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(196, 43, 28, 60) if warn else
                             (QColor(255, 255, 255, 22) if dark else QColor(0, 0, 0, 14)))
            painter.drawRoundedRect(chip, rect.height() / 2, rect.height() / 2)
            painter.setPen(QColor(255, 255, 255, 215) if dark else QColor(0, 0, 0, 190))
            painter.drawText(chip, Qt.AlignCenter, label)
            x += w + 6


class ShopPage(QWidget):
    """Вкладка «Найти игры на Plati.Market»: поиск ключей, гифтов и аккаунтов Steam и Xbox.

    Ищет открытый поиск площадки (core.search_plati) — без ключа и без входа. Найденное показывается после
    «Показать» списком или сеткой: с крупной ценой в выбранной валюте, продажами, продавцом и отзывами, его можно
    сортировать и отбирать. Покупка — только на сайте: лот открывается во внешнем браузере."""

    SORTS = (("relevance", "Сначала подходящие"), ("price_asc", "Сначала дешёвые"), ("price_desc", "Сначала дорогие"),
             ("sold", "Больше продаж"))
    PLATFORMS = (("all", "Все платформы"), ("steam", "Steam"), ("xbox", "Xbox"), ("other", "Другие"))
    VIEWS = (("list", "Списком"), ("grid", "Сеткой"))
    KIND_TITLES = {key: title for key, title, _pattern in core.SHOP_KINDS}
    PLATFORM_TITLES = {key: title for key, title, _pattern in core.SHOP_PLATFORMS}
    ITEM_PREFIX = "https://plati.market/itm/"

    def __init__(self, window):
        super().__init__()
        self.setObjectName("shopPage")
        self.win = window
        self.result = None  # последний ответ поиска: {"query", "total", "items"}
        self.shown = []  # лоты в списке сейчас — по строкам
        self.images = {}  # картинки лотов: адрес → QPixmap
        self._token = 0
        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self._on_image)
        settings = core.load_settings()

        self.title = TitleLabel("Найти игры на Plati.Market", self)
        heading = SubtitleLabel("Ключи, гифты и аккаунты Steam и Xbox", self)
        self.search = SearchLineEdit(self)
        # Подсказки в поле нет — она всплывает рядом с мышкой при наведении
        self.search.setToolTip("Название игры, например Doom — и Enter")
        self.search.setFont(resized_font(self.search.font(), 2))
        # Лупа в поле — searchSignal; Enter библиотека в него не передаёт, поэтому — отдельно
        if hasattr(self.search, "searchSignal"):
            self.search.searchSignal.connect(lambda _text: self.find())
        self.search.returnPressed.connect(self.find)
        self.search.setFixedHeight(40)
        enlarge_line_edit_buttons(self.search)
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        search_row.addWidget(self.search, 1)

        self.bar = IndeterminateProgressBar(self)
        self.bar.hide()
        # Под полем — итог поиска и «Показать», по центру. «Показать» после нажатия исчезает, а вместо неё
        # встают фильтры — выдача под ними не прыгает
        self.status = StrongBodyLabel("", self)
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        self.show_button = PrimaryPushButton("Показать", self, FIF.VIEW if hasattr(FIF, "VIEW") else FIF.SEARCH)
        self.show_button.setMinimumWidth(180)
        self.show_button.clicked.connect(self.show_results)
        self.show_button.hide()

        # Валюта, порядок, платформа и «Только игры» — запоминаются в настройках
        self.currency_box = ComboBox(self)
        self.currency_box.addItems([f"{code} {sign}" for code, (_f, sign) in core.SHOP_CURRENCIES.items()])
        codes = list(core.SHOP_CURRENCIES)
        self.currency_box.setCurrentIndex(codes.index(settings["shop_currency"])
                                          if settings["shop_currency"] in codes else 0)
        self.sort_box = ComboBox(self)
        self.sort_box.addItems([title for _key, title in self.SORTS])
        self.sort_box.setCurrentIndex(next((i for i, (k, _t) in enumerate(self.SORTS) if k == settings["shop_sort"]), 0))
        self.platform_box = ComboBox(self)
        self.platform_box.addItems([title for _key, title in self.PLATFORMS])
        self.platform_box.setCurrentIndex(next((i for i, (k, _t) in enumerate(self.PLATFORMS)
                                                if k == settings["shop_platform"]), 0))
        self.games_only = CheckBox("Только игры", self)
        self.games_only.setToolTip("Прятать читы, игровую валюту, пополнения, книги и прочие лоты без платформы "
                                   "(Steam, Xbox, EA app…), а также лоты, в названии которых нет всех слов из поиска "
                                   "(по «Battlefield 4» не покажет «Battlefield 2042»)")
        self.games_only.setChecked(bool(settings["shop_games_only"]))
        self.view_box = ComboBox(self)
        self.view_box.addItems([title for _key, title in self.VIEWS])
        self.view_box.setCurrentIndex(next((i for i, (k, _t) in enumerate(self.VIEWS)
                                            if k == settings["shop_view"]), 0))
        for box in (self.currency_box, self.sort_box, self.platform_box):
            box.currentIndexChanged.connect(self._on_filters)
        self.games_only.stateChanged.connect(self._on_filters)
        self.view_box.currentIndexChanged.connect(self._on_view)
        filters = QHBoxLayout()
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(8)
        filters.addWidget(self.currency_box)
        filters.addWidget(self.sort_box)
        filters.addWidget(self.platform_box)
        filters.addWidget(self.games_only)
        filters.addStretch(1)
        filters.addWidget(self.view_box)
        self.filters_box = QWidget(self)
        self.filters_box.setLayout(filters)
        self.filters_box.hide()

        self.list = ListWidget(self)
        self.list.setMouseTracking(True)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setMovement(QListView.Static)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.delegate = ShopItemDelegate(self)
        self.list.setItemDelegate(self.delegate)
        self.grid_fit = GridFit(self.list, QSize(ShopItemDelegate.CARD_W, ShopItemDelegate.CARD_H), gap=4)
        self.list.viewport().installEventFilter(self)  # колесо в сетке — см. eventFilter
        self.list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.list.currentRowChanged.connect(lambda row: self.open_button.setEnabled(0 <= row < len(self.shown)))
        self.list.hide()
        self._apply_view()
        self.open_button = PushButton("Открыть на Plati.Market", self, FIF.LINK)
        self.open_button.setToolTip("Страница лота — во внешнем браузере. Двойной щелчок по лоту — то же самое")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self.open_selected)
        self.open_button.hide()

        note = plain_label("Plati.Market — площадка частных продавцов. Перед покупкой проверьте отзывы о продавце, "
                           "регион и способ активации. Покупка проходит на сайте: программа ничего не покупает, "
                           "не входит в ваши аккаунты и не знает о покупках.", self, caption=True)
        note.setTextColor(*WARNING_TEXT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 20, 36, 28)
        layout.setSpacing(12)
        layout.addWidget(self.title)
        layout.addWidget(heading)
        # Заголовки всегда на месте, сверху. Пока выдачи нет, поле поиска стоит посередине окна — пустые места
        # сверху и снизу поровну. Нажали «Показать» — поле поднимается под заголовки, выдача занимает остальное
        self.top_spacer = QWidget(self)
        self.top_spacer.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        layout.addWidget(self.top_spacer, 1)
        layout.addLayout(search_row)
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        layout.addWidget(self.show_button, 0, Qt.AlignHCenter)
        layout.addWidget(self.filters_box)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.open_button, 0, Qt.AlignLeft)
        self.spacer = QWidget(self)  # пока списка нет — пустое место, чтобы подсказка стояла внизу
        self.spacer.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        layout.addWidget(self.spacer, 1)
        layout.addWidget(note)
        self.mini = MiniPlayerSpot(self, self.title)
        self._set_status("Введите название игры и нажмите Enter или лупу в поле. Цены, продажи и отзывы — "
                         "с Plati.Market.")

    # --- Поиск ---
    def find(self, query=None):
        """Искать query (или то, что в поле поиска)."""
        if isinstance(query, str):
            self.search.setText(query)
        query = re.sub(r"\s+", " ", self.search.text()).strip()
        if self.bar.isVisible() and query == getattr(self, "_query", None):
            return  # этот поиск уже идёт (Enter и лупа подряд)
        if len(query) < core.PLATI_MIN_QUERY:
            self._set_status(f"Введите хотя бы {core.PLATI_MIN_QUERY} буквы названия.")
            return
        self._token += 1
        token = self._token
        self._query = query
        self.result = None
        self._hide_results()
        self.bar.show()
        self._set_status(f"Ищу «{query}» на Plati.Market…")
        worker = Worker(core.search_plati, query, parent=self)
        worker.finished.connect(lambda result: token == self._token and self._on_found(result))
        worker.failed.connect(lambda message: token == self._token and self._on_failed(message))
        worker.start()

    def _on_found(self, result):
        self.bar.hide()
        self.result = result
        if not result["items"]:
            self._set_status(f"По «{result['query']}» на Plati.Market ничего не нашлось. Попробуйте название "
                             "по-английски или короче.")
            return
        self._update_status()
        self.show_button.show()

    def _on_failed(self, message):
        self.bar.hide()
        self._set_status("Plati.Market не ответил: " + message.split(": ", 1)[-1] + ". Попробуйте ещё раз через "
                         "минуту.", warning=True)

    def _update_status(self):
        result = self.result
        if not result:
            return
        fitting = len(self._filtered())
        text = f"Найдено {offers_word(result['total'])}"
        if result["total"] > len(result["items"]):
            text += f", загружены {len(result['items'])} самых подходящих"
        if fitting != len(result["items"]):
            text += f" · под фильтры подходит {fitting}"
        self._set_status(text + ".")

    def _set_status(self, text, warning=False):
        self.status.setText(text)
        if warning:
            self.status.setTextColor(*WARNING_TEXT)
        else:
            self.status.setTextColor(QColor(0, 0, 0), QColor(255, 255, 255))

    # --- Список ---
    def show_results(self):
        self.show_button.hide()
        self.top_spacer.hide()
        self.filters_box.show()
        self.list.show()
        self.open_button.show()
        self.spacer.hide()
        self._fill()

    def _hide_results(self):
        self.show_button.hide()
        self.filters_box.hide()
        self.list.hide()
        self.list.clear()
        self.shown, self.images = [], {}
        self.loader.clear()
        self.open_button.hide()
        self.spacer.show()

    def _currency(self):
        return list(core.SHOP_CURRENCIES)[max(0, self.currency_box.currentIndex())]

    def _filtered(self):
        """Лоты под выбранные платформу и «Только игры» — в выбранном порядке."""
        items = (self.result or {}).get("items") or []
        platform = self.PLATFORMS[max(0, self.platform_box.currentIndex())][0]
        if platform in ("steam", "xbox"):
            items = [i for i in items if platform in i["platforms"]]
        elif platform == "other":
            items = [i for i in items if "steam" not in i["platforms"] and "xbox" not in i["platforms"]]
        if self.games_only.isChecked():
            # Только игры: лот с платформой (книги «Контрольная…» по запросу «Control» её не называют), не чит
            # и не валюта, и в названии — все слова из поиска
            wanted = core.shop_words(self.result["query"])
            items = [i for i in items if i["platforms"] and not i["junk"] and wanted <= set(i["words"])]
        sort = self.SORTS[max(0, self.sort_box.currentIndex())][0]
        currency = self._currency()
        if sort in ("price_asc", "price_desc"):
            priced = [i for i in items if i["prices"].get(currency) is not None]
            priced.sort(key=lambda i: i["prices"][currency], reverse=sort == "price_desc")
            items = priced + [i for i in items if i["prices"].get(currency) is None]  # без цены — в конце
        elif sort == "sold":
            # Скрытые продажи — не ноль, а «неизвестно»: такие лоты после тех, где число видно
            items = sorted(items, key=lambda i: (i["sold"] is None, -(i["sold"] or 0)))
        return items

    def _fill(self):
        self.list.clear()
        self.shown = self._filtered()
        for item in self.shown:
            entry = QListWidgetItem()
            entry.setData(Qt.UserRole, item)
            entry.setToolTip(item["name"] if not item["name_eng"] or item["name_eng"] == item["name"]
                             else f"{item['name']}\n{item['name_eng']}")
            self.list.addItem(entry)
            if item["image"] not in self.images:
                self.loader.request(item["image"])
        self.open_button.setEnabled(False)
        self._update_status()
        if not self.shown and self.result and self.result["items"]:
            self._set_status(self.status.text() + " Смените платформу или снимите «Только игры».")

    def _apply_view(self):
        """Список строками во всю ширину или сеткой карточек — как выбрано."""
        mode = self.VIEWS[max(0, self.view_box.currentIndex())][0]
        self.delegate.mode = mode
        if mode == "grid":
            self.list.setViewMode(QListView.IconMode)
            self.list.setFlow(QListView.LeftToRight)
            self.list.setWrapping(True)
            self.grid_fit.fit(force=True)  # карточки — ровно по ширине, без пустой полосы справа
        else:
            self.list.setViewMode(QListView.ListMode)
            self.list.setFlow(QListView.TopToBottom)
            self.list.setWrapping(False)
            self.list.setGridSize(QSize())
        self.list.setMovement(QListView.Static)  # карточки не перетаскиваются
        self.list.setResizeMode(QListView.Adjust)
        self.list.setSpacing(0)
        # Смена вида возвращает прокрутку «по строке» — тогда ползунок в сетке перескакивает через десятки рядов
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.doItemsLayout()

    def _on_view(self, *_):
        core.save_settings(shop_view=self.VIEWS[max(0, self.view_box.currentIndex())][0])
        self._apply_view()

    @staticmethod
    def _price_text(value, currency):
        sign = core.SHOP_CURRENCIES[currency][1]
        if value is None:
            return "цена не указана"
        text = f"{value:,.0f}" if currency == "RUB" or value >= 1000 else f"{value:,.2f}"
        return text.replace(",", " ").replace(".", ",") + f" {sign}"

    @staticmethod
    def _seller_text(item):
        return f"{item['seller'] or 'Продавец'} · 👍 {number_text(item['good'])}  👎 {number_text(item['bad'])}"

    def _labels(self, item):
        """Метки лота: платформа, что это за товар, DLC, регион; «не игра?» — если похоже на чит или валюту."""
        labels = [self.PLATFORM_TITLES[p] for p in item["platforms"]]
        if item["kind"]:
            labels.append(self.KIND_TITLES[item["kind"]])
        if item["dlc"]:
            labels.append("DLC")
        labels += item["regions"]
        if item["junk"]:
            labels.append("не игра?")
        return labels or ["платформа не указана"]

    def _on_image(self, url, content):
        pixmap = QPixmap()
        if not content or not pixmap.loadFromData(content):
            return
        if max(pixmap.width(), pixmap.height()) > 320:  # на карточку больше не нужно — меньше памяти
            pixmap = pixmap.scaled(320, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.images[url] = pixmap
        self.list.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mini.place()
        if self.delegate.mode == "list":
            self.list.doItemsLayout()  # строки — во всю новую ширину

    def _on_filters(self, *_):
        sort = self.SORTS[max(0, self.sort_box.currentIndex())][0]
        platform = self.PLATFORMS[max(0, self.platform_box.currentIndex())][0]
        core.save_settings(shop_currency=self._currency(), shop_sort=sort, shop_platform=platform,
                           shop_games_only=self.games_only.isChecked())
        if self.list.isVisible():
            self._fill()
        else:
            self._update_status()

    # --- Ссылки ---
    def open_selected(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self.shown):
            return
        item = self.shown[row]
        url = item["url"]
        if not url.startswith(self.ITEM_PREFIX):  # открываем только страницы лотов на plati.market
            return
        core.log.info("Найти игры: открываю лот %s на Plati.Market", item["id"])
        QDesktopServices.openUrl(QUrl(url))

    WHEEL_STEP = 110  # пикселей за щелчок колеса в сетке — треть карточки

    def eventFilter(self, obj, event):
        if (obj is self.list.viewport() and event.type() == QEvent.Wheel and self.delegate.mode == "grid"
              and not event.modifiers() & Qt.ControlModifier):
            # В сетке Qt крутит по целому ряду карточек на каждую «строку» колеса — три ряда за щелчок.
            # Крутим сами, по пикселям; тачпад присылает точные пиксели — их и берём
            bar = self.list.verticalScrollBar()
            pixels = event.pixelDelta().y()
            delta = pixels if pixels else round(event.angleDelta().y() / 120 * self.WHEEL_STEP)
            bar.setValue(bar.value() - delta)
            return True
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.mini.place)
        QTimer.singleShot(0, self.search.setFocus)


def number_text(value):
    """12345 → «12 345»."""
    return f"{int(value):,}".replace(",", " ")


def enlarge_line_edit_buttons(edit, icon=15, size=QSize(38, 32)):
    """Лупа и крестик внутри поля поиска крупнее: у библиотеки они 10 пикселей — в высоком поле едва видны."""
    for name in ("searchButton", "clearButton"):
        button = getattr(edit, name, None)
        if button is not None:
            button.setFixedSize(size)
            button.setIconSize(QSize(icon, icon))


def offers_word(count):
    """«1 предложение», «3 предложения», «45 предложений»."""
    n = abs(int(count)) % 100
    word = "предложений" if 11 <= n <= 14 else {1: "предложение", 2: "предложения", 3: "предложения",
                                                 4: "предложения"}.get(n % 10, "предложений")
    return f"{number_text(count)} {word}"


# Имена из других частей ui: их подставляет ui/__init__.py, когда загружены все части (части
# ссылаются друг на друга). Импорт ниже — только для подсказок редактора
if TYPE_CHECKING:
    from .media import ImageLoader
    from .dialogs import WARNING_TEXT
    from .game_widgets import resized_font
    from .library import GridFit, MiniPlayerSpot, two_lines
    from .port_widgets import plain_label
