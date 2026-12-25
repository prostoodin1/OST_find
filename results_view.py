"""Result list drawn as cards. Item data stays in ordinary QTreeWidget roles."""
from __future__ import annotations

from urllib.parse import urlparse

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QStyle, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem

URL_ROLE = Qt.ItemDataRole.UserRole
SUMMARY_ROLE = URL_ROLE + 1
BADGE_ROLE = URL_ROLE + 2

# Columns: 0 sources, 1 title (the only visible one), 2 link.
SOURCES, TITLE, LINK = range(3)


def make_item(sources: str, title: str, url: str, summary: str = '', badge: str = '') -> QTreeWidgetItem:
    item = QTreeWidgetItem([sources, title, url])
    item.setData(0, URL_ROLE, url)
    item.setData(0, SUMMARY_ROLE, ' '.join(summary.split()))
    item.setData(0, BADGE_ROLE, badge)
    return item


class CardDelegate(QStyledItemDelegate):
    HEIGHT = 92

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        row = index.siblingAtColumn(0)
        url = row.data(URL_ROLE) or ''
        host = (urlparse(url).hostname or url).removeprefix('www.')
        summary = row.data(SUMMARY_ROLE) or url
        badge = row.data(BADGE_ROLE) or ''

        painter.save()
        card = option.rect.adjusted(0, 0, -4, 0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.fillRect(card, QColor('#161616' if selected else '#0c0c0c' if hovered else '#000000'))
        painter.fillRect(QRect(card.left(), card.bottom(), card.width(), 1), QColor('#222222'))
        if selected or hovered:
            painter.fillRect(QRect(card.left(), card.top(), 3, card.height()),
                             QColor('#ffffff' if selected else '#666666'))

        inner = card.adjusted(14, 8, -14, -8)
        font = QFont(option.font)

        badge_width = 0
        if badge:
            font.setPixelSize(12)
            painter.setFont(font)
            badge_width = QFontMetrics(font).horizontalAdvance(badge) + 18
            pill = QRect(inner.right() - badge_width, inner.top() + 1, badge_width, 20)
            painter.setPen(QColor('#555555'))
            painter.drawRect(pill)
            painter.setPen(QColor('#e6e6e6'))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, badge)
            badge_width += 12

        def line(text, top, height, size, color, width, bold=False):
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QColor(color))
            metrics = QFontMetrics(font)
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(width, 0))
            painter.drawText(QRect(inner.left(), top, width, height),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            return metrics.horizontalAdvance(text)

        line(index.siblingAtColumn(TITLE).data() or url, inner.top(), 24, 15, '#ffffff',
             inner.width() - badge_width, bold=True)
        used = line(host, inner.top() + 26, 20, 12, '#c4c4c4', inner.width() // 2)
        sources = index.siblingAtColumn(SOURCES).data() or ''
        font.setPixelSize(12)
        painter.setPen(QColor('#777777'))
        painter.setFont(font)
        painter.drawText(QRect(inner.left() + used, inner.top() + 26, inner.width() - used, 20),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(font).elidedText('  ·  ' + sources, Qt.TextElideMode.ElideRight,
                                                       inner.width() - used))
        line(summary, inner.top() + 48, 20, 13, '#9a9a9a', inner.width())
        painter.restore()


class ResultsList(QTreeWidget):
    """Cards with a hint in place of an empty list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.empty_text = ''
        self.setColumnCount(3)
        self.setHeaderHidden(True)
        self.setColumnHidden(SOURCES, True)
        self.setColumnHidden(LINK, True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(TITLE, self.header().ResizeMode.Stretch)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setUniformRowHeights(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setItemDelegate(CardDelegate(self))
        self.setAccessibleName('Результаты поиска')

    def apply_filter(self, text: str) -> int:
        """Hide cards that lack any of the typed words; return how many remain."""
        words = text.casefold().split()
        shown = 0
        for index in range(self.topLevelItemCount()):
            item = self.topLevelItem(index)
            haystack = ' '.join([item.text(SOURCES), item.text(TITLE), item.text(LINK),
                                 item.data(0, SUMMARY_ROLE) or '']).casefold()
            hidden = not all(word in haystack for word in words)
            item.setHidden(hidden)
            shown += not hidden
        return shown

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.topLevelItemCount() or not self.empty_text:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor('#777777'))
        painter.drawText(self.viewport().rect().adjusted(40, 40, -40, -40),
                         Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.empty_text)
