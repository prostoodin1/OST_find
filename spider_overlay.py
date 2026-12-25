"""DOM-anchored spider. Every collection event contains real page data."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

# Rest position of each foot and its hip, in body coordinates (-y is forward).
FEET = [(-44, -56), (-66, -22), (-66, 20), (-46, 56), (44, -56), (66, -22), (66, 20), (46, 56)]
HIPS = [(-7, -14), (-9, -9), (-9, -3), (-7, 2), (7, -14), (9, -9), (9, -3), (7, 2)]
GAIT = ({0, 2, 5, 7}, {1, 3, 4, 6})  # alternating groups: one stands while the other steps
UPPER, LOWER, STEP_TIME = 34.0, 46.0, .15
CONTACT = .62
WHITE, BLACK = QColor('#ffffff'), QColor('#000000')


def knee(hip, foot, side):
    """Two-segment joint position, bent away from the body."""
    dx, dy = foot.x() - hip.x(), foot.y() - hip.y()
    reach = math.hypot(dx, dy) or 1.0
    span = min(max(reach, LOWER - UPPER + 1), UPPER + LOWER - 1)
    along = (UPPER ** 2 - LOWER ** 2 + span ** 2) / (2 * span)
    height = math.sqrt(max(0.0, UPPER ** 2 - along ** 2))
    ux, uy = dx / reach, dy / reach
    return QPointF(hip.x() + ux * along + uy * height * side, hip.y() + uy * along - ux * height * side)


@dataclass
class Target:
    key: str
    text: str
    url: str
    kind: str
    rect: tuple[float, float, float, float]

    @property
    def center(self):
        x, y, width, height = self.rect
        return x + width / 2, y + height / 2


def parse_targets(payload, width, height):
    """Validate untrusted DOM geometry before using it for drawing/collection."""
    targets = []
    seen = set()
    if not isinstance(payload, list):
        return targets
    for item in payload[:120]:
        if not isinstance(item, dict):
            continue
        rect = item.get('rect')
        if not isinstance(rect, list) or len(rect) != 4:
            continue
        try:
            x, y, w, h = map(float, rect)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h)) or w < 3 or h < 3:
            continue
        if x >= width or y >= height or x + w <= 0 or y + h <= 0:
            continue
        text = str(item.get('text') or '').strip()[:350]
        url = str(item.get('url') or '')[:4096]
        kind = item.get('kind')
        if kind not in {'link', 'text'} or not text or not url.startswith(('http://', 'https://')):
            continue
        key = kind + '|' + url + '|' + text
        if key in seen:
            continue
        seen.add(key)
        left, top = max(0, x), max(0, y)
        clipped = (left, top, min(width, x + w) - left, min(height, y + h) - top)
        targets.append(Target(key, text, url, kind, clipped))
    return targets


class SpiderOverlay(QWidget):
    collected = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.active = False
        self.size_factor = 1.0  # mini spiders are drawn smaller
        self.targets = []
        self.seen = set()
        self.current = None
        self.body = None
        self.angle = 0.0
        self.feet = []
        self.steps = {}
        self.packets = []
        self.count = 0
        self.contact = 0.0
        self.previous = time.monotonic()
        self.clock = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.animate)

    def reset_page(self):
        self.targets = []
        self.current = None
        self.body = None
        self.feet = []
        self.steps = {}
        self.packets = []
        self.contact = 0.0

    def reset_session(self):
        self.reset_page()
        self.seen.clear()
        self.count = 0

    def set_targets(self, payload):
        self.targets = parse_targets(payload, self.width(), self.height())
        if self.current:
            updated = next((target for target in self.targets if target.key == self.current.key), None)
            if updated:
                self.current = updated
            else:
                self.current = None
                self.contact = 0.0

    def set_active(self, active):
        self.active = active
        self.previous = time.monotonic()
        self.setVisible(active)
        if active:
            self.timer.start()
        else:
            self.timer.stop()

    def advance(self, dt):
        """One bounded simulation step; deterministic and usable in tests."""
        dt = min(max(dt, 0), .08)
        self.clock += dt
        width, height = self.width(), self.height()
        if self.body is None:
            self.body = [width * .5, height * .55]
        self.packets = [packet for packet in self.packets if self.clock - packet['born'] < 1.8]
        if self.current is None:
            candidates = [target for target in self.targets if target.key not in self.seen]
            if candidates:
                # Spatial locality makes the crawler walk between nearby DOM nodes.
                self.current = min(candidates, key=lambda target: math.dist(self.body, target.center))
        if self.current:
            tx, ty = self.current.center
            gx = min(max(tx, 65), max(65, width - 65))
            gy = min(max(ty + 65, 70), max(70, height - 70))
        else:
            gx = width * .5 + math.sin(self.clock * .35) * width * .15
            gy = height * .5 + math.cos(self.clock * .45) * height * .16
        dx, dy = gx - self.body[0], gy - self.body[1]
        distance = math.hypot(dx, dy)
        if distance > 2:
            travel = min(distance, dt * 210)
            self.body[0] += dx / distance * travel
            self.body[1] += dy / distance * travel
            desired = math.atan2(dy, dx) + math.pi / 2
            delta = (desired - self.angle + math.pi) % (math.pi * 2) - math.pi
            self.angle += delta * min(1, dt * 5)
        if self.current and distance < 14:
            self.contact += dt
            if self.contact >= CONTACT:
                target = self.current
                self.seen.add(target.key)
                self.count += 1
                self.packets.append({'target': target, 'born': self.clock, 'origin': target.center})
                self.current = None
                self.contact = 0.0
                self.collected.emit({'text': target.text, 'url': target.url, 'kind': target.kind})
        else:
            self.contact = 0.0
        self.update_feet(dt)

    def local(self, x, y):
        c, s = math.cos(self.angle), math.sin(self.angle)
        return QPointF(self.body[0] + x * c - y * s, self.body[1] + x * s + y * c)

    def update_feet(self, dt):
        while len(self.feet) < 8:
            self.feet.append(self.local(*FEET[len(self.feet)]))
        for index, (x, y) in enumerate(FEET):
            home = self.local(x, y)
            if index in (0, 4) and self.current and self.contact > 0:
                # Both front legs reach for the element being collected.
                self.steps.pop(index, None)
                rect = self.current.rect
                grab = QPointF(rect[0] + rect[2] * (.3 if index == 0 else .7), rect[1] + rect[3])
                if math.hypot(grab.x() - home.x(), grab.y() - home.y()) > 60:
                    grab = QPointF(*self.current.center)
                self.feet[index] += (grab - self.feet[index]) * min(1, dt * 12)
                continue
            if index in self.steps:
                start, progress = self.steps[index]
                progress += dt / STEP_TIME
                if progress >= 1:
                    self.feet[index] = home
                    del self.steps[index]
                else:
                    ease = progress * progress * (3 - 2 * progress)
                    self.feet[index] = start + (home - start) * ease
                    self.steps[index] = (start, progress)
                continue
            drift = math.hypot(self.feet[index].x() - home.x(), self.feet[index].y() - home.y())
            group = GAIT[0] if index in GAIT[0] else GAIT[1]
            other_stepping = any(leg not in group for leg in self.steps)
            if drift > 44 or (drift > 18 and not other_stepping):
                self.steps[index] = (QPointF(self.feet[index]), 0.0)

    def animate(self):
        now = time.monotonic()
        self.advance(now - self.previous)
        self.previous = now
        self.raise_()
        self.update()

    @staticmethod
    def stroke(painter, points, width):
        """White line with a black rim, readable on light and dark pages alike."""
        for color, extra in ((BLACK, 3.0), (WHITE, 0.0)):
            painter.setPen(QPen(color, width + extra, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF(points))

    @staticmethod
    def disc(painter, center, rx, ry, fill, edge, width=1.6):
        painter.setPen(QPen(edge, width))
        painter.setBrush(fill)
        painter.drawEllipse(center, rx, ry)

    def brackets(self, painter, rect):
        """Four corner marks around the element the spider is working on."""
        rect = rect.adjusted(-4, -3, 4, 3)
        size = min(12.0, rect.width() / 3, rect.height())
        for corner, dx, dy in ((rect.topLeft(), 1, 1), (rect.topRight(), -1, 1),
                               (rect.bottomLeft(), 1, -1), (rect.bottomRight(), -1, -1)):
            self.stroke(painter, [corner + QPointF(dx * size, 0), corner, corner + QPointF(0, dy * size)], 2)

    def status_text(self):
        if self.current:
            verb = 'БЕРУ' if self.contact > 0 else 'ИДУ К'
            what = 'ссылке' if self.current.kind == 'link' else 'тексту'
            if self.contact > 0:
                what = 'ссылку' if self.current.kind == 'link' else 'текст'
            return f'{verb} {what}: {self.current.text}'
        if any(target.key not in self.seen for target in self.targets):
            return 'выбираю следующий элемент'
        return 'осматриваю страницу'

    def paintEvent(self, event):
        if not self.active or self.body is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont('Consolas')
        font.setPixelSize(12)
        painter.setFont(font)
        metrics = painter.fontMetrics()

        # Quiet dots on everything still to visit; a tick on what is already taken.
        for target in self.targets[:35]:
            x, y, _, height = target.rect
            mark = QPointF(x - 6, y + min(height, 18) / 2)
            if target.key in self.seen:
                self.stroke(painter, [mark + QPointF(-4, 0), mark + QPointF(-1, 3), mark + QPointF(4, -3)], 1.4)
            else:
                self.disc(painter, mark, 2.4, 2.4, WHITE, BLACK, 1.2)

        center = QPointF(*self.body)
        if self.current:
            rect = QRectF(*self.current.rect)
            self.brackets(painter, rect)
            painter.setPen(QPen(QColor(0, 0, 0, 160), 2.4, Qt.PenStyle.DashLine))
            painter.drawLine(center, QPointF(*self.current.center))
            painter.setPen(QPen(WHITE, 1, Qt.PenStyle.DashLine))
            painter.drawLine(center, QPointF(*self.current.center))

        painter.save()  # everything that is the spider itself scales around its centre
        painter.translate(center)
        painter.scale(self.size_factor, self.size_factor)
        painter.translate(-center)
        # Silk thread from the top edge.
        self.stroke(painter, [QPointF(self.width() * .5, 0), self.local(0, 30)], .6)

        # Soft shadow, then legs under the body.
        self.disc(painter, center + QPointF(5, 9), 24, 24, QColor(0, 0, 0, 60), QColor(0, 0, 0, 0))
        for index, foot in enumerate(self.feet):
            side = -1 if index < 4 else 1
            hip = self.local(*HIPS[index])
            joint = knee(hip, foot, -side if index % 4 > 1 else side)
            if index in self.steps:  # a lifted leg arches upwards
                joint += QPointF(0, -9 * math.sin(self.steps[index][1] * math.pi))
            self.stroke(painter, [hip, joint], 3.4)
            self.stroke(painter, [joint, foot], 1.8)
            self.disc(painter, joint, 2.6, 2.6, BLACK, WHITE, 1.2)
            self.disc(painter, foot, 2.2, 2.2, WHITE, BLACK, 1.2)

        painter.save()
        painter.translate(center)
        painter.rotate(math.degrees(self.angle))
        breathe = 1 + .03 * math.sin(self.clock * 3)
        self.disc(painter, QPointF(0, 17), 15 * breathe, 19 * breathe, BLACK, WHITE, 2)  # abdomen
        self.stroke(painter, [QPointF(-6, 12), QPointF(0, 19), QPointF(6, 12)], 1.4)
        self.stroke(painter, [QPointF(-5, 21), QPointF(0, 27), QPointF(5, 21)], 1.4)
        self.disc(painter, QPointF(0, -9), 11, 12, BLACK, WHITE, 2)  # head
        blink = .25 if self.clock % 3.7 < .12 else 1.0
        for x, y, radius in ((-4.4, -14, 2.8), (4.4, -14, 2.8), (-8, -9, 1.3), (8, -9, 1.3)):
            self.disc(painter, QPointF(x, y), radius, radius * blink, WHITE, WHITE, .5)
        self.stroke(painter, [QPointF(-3, -20), QPointF(-4, -25), QPointF(-1.5, -27)], 1.2)  # fangs
        self.stroke(painter, [QPointF(3, -20), QPointF(4, -25), QPointF(1.5, -27)], 1.2)
        painter.restore()

        if self.current and self.contact > 0:  # how far the collection has got
            ring = QRectF(center.x() - 36, center.y() - 36, 72, 72)
            span = -int(360 * 16 * min(1, self.contact / CONTACT))
            for color, width in ((BLACK, 6), (WHITE, 3)):
                painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawArc(ring, 90 * 16, span)

        painter.restore()

        # Collected fragments fly to the counter.
        destination = QPointF(self.width() - 56, self.height() - 17)
        for packet in self.packets:
            progress = min(1, (self.clock - packet['born']) / .9)
            if progress >= 1:
                continue
            start = QPointF(*packet['origin'])
            position = start + (destination - start) * (progress * progress)
            text = metrics.elidedText(packet['target'].text, Qt.TextElideMode.ElideRight, 190)
            chip = QRectF(position.x() - metrics.horizontalAdvance(text) / 2 - 7, position.y() - 10,
                          metrics.horizontalAdvance(text) + 14, 20)
            chip.moveLeft(min(max(chip.left(), 4), max(4, self.width() - chip.width() - 4)))
            painter.setOpacity(1 - .6 * progress)
            painter.fillRect(chip, WHITE)
            painter.setPen(BLACK)
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
            painter.setOpacity(1)

        # One plain-language line saying what is happening.
        bar = QRectF(0, self.height() - 32, self.width(), 32)
        painter.fillRect(bar, QColor(0, 0, 0, 235))
        painter.fillRect(QRectF(0, bar.top(), self.width(), 1), WHITE)
        counter = f'собрано {self.count}'
        counter_width = metrics.horizontalAdvance(counter) + 20
        painter.setPen(WHITE)
        painter.drawText(bar.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, counter)
        room = max(0, int(self.width() - counter_width - 22))
        painter.drawText(bar.adjusted(10, 0, -counter_width, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText('> ' + self.status_text(), Qt.TextElideMode.ElideRight, room))
