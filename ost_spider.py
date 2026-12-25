"""OST Finder Spider: native desktop UI and an off-the-record Chromium browser."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDockWidget, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QStackedLayout, QTabWidget, QTextBrowser, QToolButton, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from ost_find import APP_VERSION, Finding, default_output_dir, detect_query_type, normalize_result_url, run_search, save_reports
from spider_overlay import SpiderOverlay as WireframeSpider
from results_view import TITLE, URL_ROLE, ResultsList, make_item
from search_quality import analyse, llm_review, html_report, parse_query
from subject import search_variants
from updater import auto_updates_enabled, set_auto_updates, check_release, stage_update, schedule_install


STYLE = """
QWidget { background:#000000; color:#e6e6e6; font-family:'Cascadia Mono','Consolas'; font-size:13px; }
QFrame#header { border-bottom:1px solid #2a2a2a; }
QLabel#brand { font-size:22px; font-weight:700; letter-spacing:4px; color:#ffffff; }
QLabel#eyebrow { color:#8a8a8a; font-size:11px; letter-spacing:2px; }
QLabel#muted { color:#8a8a8a; }
QLabel#badge { color:#ffffff; border:1px solid #5a5a5a; padding:6px 12px; }
QLabel#metric { font-size:14px; color:#ffffff; }
QLabel#warning { color:#e6e6e6; border:1px dashed #8a8a8a; padding:8px 10px; }
QFrame#options { border:1px solid #2a2a2a; }
QFrame#options QLabel, QFrame#options QCheckBox { background:transparent; }
QLineEdit, QSpinBox, QComboBox { background:#0a0a0a; border:1px solid #333333; padding:9px 10px; color:#ffffff;
    selection-background-color:#ffffff; selection-color:#000000; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border:1px solid #ffffff; }
QLineEdit:disabled, QComboBox:disabled { color:#666666; border-color:#222222; }
QComboBox QAbstractItemView { background:#0a0a0a; border:1px solid #555555; selection-background-color:#ffffff; selection-color:#000000; }
QPushButton, QToolButton { background:#000000; border:1px solid #3d3d3d; padding:8px 13px; }
QPushButton:hover, QToolButton:hover { border-color:#ffffff; }
QPushButton:disabled { color:#555555; border-color:#222222; }
QToolButton:checked { background:#ffffff; color:#000000; }
QToolButton::menu-indicator { image:none; }
QPushButton#primary { background:#ffffff; color:#000000; font-weight:700; border:1px solid #ffffff; padding:9px 24px; }
QPushButton#primary:hover { background:#cfcfcf; }
QPushButton#primary:disabled { background:#333333; border-color:#333333; color:#888888; }
QMenu { background:#0a0a0a; border:1px solid #555555; padding:4px; }
QMenu::item { padding:7px 22px; }
QMenu::item:selected { background:#ffffff; color:#000000; }
QTabWidget::pane { border:none; border-top:1px solid #2a2a2a; }
QTabBar::tab { background:#000000; padding:9px 16px; color:#8a8a8a; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color:#ffffff; border-bottom:2px solid #ffffff; }
QTreeWidget { background:#000000; border:none; outline:0; }
QPlainTextEdit { background:#000000; color:#bdbdbd; border:none; padding:8px; }
QTextBrowser { background:#000000; color:#d0d0d0; border:none; padding:12px; font-size:14px; }
QProgressBar { background:#1c1c1c; border:none; max-height:3px; }
QProgressBar::chunk { background:#ffffff; }
QScrollBar:vertical { background:transparent; width:8px; margin:0; }
QScrollBar::handle:vertical { background:#444444; min-height:32px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:none; }
QDockWidget { color:#ffffff; }
QDockWidget::title { background:#0f0f0f; border-bottom:1px solid #2a2a2a; padding:9px; }
QToolTip { background:#000000; color:#ffffff; border:1px solid #777777; }
"""


def safe_web_url(value: str) -> str:
    try:
        value = normalize_result_url(value)
        parsed = urlparse(value)
        return value if parsed.hostname and not parsed.username and not parsed.password else ""
    except (ValueError, UnicodeError):
        return ''


class PublicPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return url.scheme() in {"http", "https", "about", "data"} or url.toString() == 'chrome://credits/'

    def javaScriptConsoleMessage(self, level, message, line, source):
        # Page content is untrusted; it must not write to the app's operator log.
        pass


class BrowserView(QWebEngineView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.spider = WireframeSpider(self)
        self.spider.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.spider.setGeometry(self.rect())
        self.spider.raise_()


class PrivateBrowser(QWidget):
    findings = Signal(list)
    completed = Signal(list)
    status = Signal(str)

    SEARCH_SCRIPT = """JSON.stringify(Array.from(document.querySelectorAll(
        'a[data-testid="result-title-a"], a.result__a:not(.related-searches__link), article h2 a, li.b_algo h2 a'
    )).slice(0,25).map(a => ({title:(a.innerText || a.textContent || '').trim(),url:a.href})))"""
    PAGE_SCRIPT = """JSON.stringify({title:document.title, url:location.href,
        summary:(document.querySelector('meta[name="description"]') || {}).content || ''})"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.generation = 0
        self.urls = []
        self.errors = []
        self.limit = 5
        self.stage = "idle"
        self.tour_timer = QTimer(self)
        self.tour_timer.setInterval(250)
        self.tour_timer.timeout.connect(self.poll_targets)
        self.search_deadline = QTimer(self)
        self.search_deadline.setSingleShot(True)
        self.search_deadline.timeout.connect(self.end_budget)
        self.tour_kind = 'search'
        self.poll_pending = False
        self.tour_count = 0
        self.empty_polls = 0
        self.tour_started = 0
        self.tour_callback = None
        resource_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
        self.targets_script = (resource_root / 'browser_targets.js').read_text(encoding='utf-8')
        self.profile = QWebEngineProfile(self)  # Unnamed = off-the-record.
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.profile.downloadRequested.connect(lambda download: download.cancel())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.address.setPlaceholderText("Временный профиль · история не сохраняется")
        self.address.setAccessibleName("Адрес приватного браузера")
        layout.addWidget(self.address)
        self.view = BrowserView()
        page = PublicPage(self.profile, self.view)
        self.view.setPage(page)
        page.permissionRequested.connect(lambda permission: permission.deny())
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, False)
        dark_mode = getattr(QWebEngineSettings.WebAttribute, 'ForceDarkMode', None)
        if dark_mode is not None:
            page.settings().setAttribute(dark_mode, True)
        self.view.setZoomFactor(.8)
        self.view.setMinimumSize(360, 310)
        self.view.urlChanged.connect(lambda url: self.address.setText(url.toString() if url.scheme() in {'http', 'https'} else ''))
        self.view.loadFinished.connect(self.loaded)
        self.view.spider.collected.connect(self.capture_target)
        # Keep the overlay above Chromium's replaceable rendering widget,
        # including when the dock becomes a separate native window.
        canvas = QWidget()
        stack = QStackedLayout(canvas)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        stack.addWidget(self.view)
        self.view.spider.setParent(canvas)
        stack.addWidget(self.view.spider)
        stack.setCurrentWidget(self.view.spider)
        self.view.spider.hide()
        layout.addWidget(canvas, 1)
        self.note = QLabel("INCOGNITO · cookies и история хранятся в памяти")
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.view.setHtml("""<html><body style='background:#000;color:#9a9a9a;font:14px Consolas,monospace;padding:30px'>
            <p style='color:#fff;letter-spacing:4px'>&gt; SPIDER_</p>
            <h2 style='color:#fff;font-weight:400'>Окно наблюдения</h2>
            <p>Начните поиск: здесь откроется браузер.<br>Паук пройдёт по страницам и соберёт ссылки.</p>
            <p style='font-size:12px;color:#666'>публичные страницы / временная сессия</p>
            </body></html>""")

    def navigate(self, url, stage):
        self.tour_timer.stop()
        self.view.spider.reset_page()
        self.generation += 1
        generation = self.generation
        self.stage = stage
        self.waiting_load = True
        self.view.load(QUrl(url))
        QTimer.singleShot(18000, lambda: self.expired(generation))

    def start(self, query, limit, budget=20000):
        self.budget = budget
        self.search_deadline.start(budget)
        self.busy = True
        self.errors = []
        self.urls = []
        self.limit = limit
        self.view.spider.reset_session()
        self.view.setEnabled(False)
        self.view.spider.set_active(True)
        self.status.emit('Браузер: открываю поисковую страницу')
        self.navigate('https://duckduckgo.com/?q=' + quote_plus(query) + '&ia=web', 'search')

    def end_budget(self):
        if self.busy:
            self.errors.append(f'Browser: time budget exceeded ({self.budget // 1000}s), partial results retained')
            self.urls.clear()
            self.waiting_load = False
            self.view.stop()
            self.next_page()

    def expired(self, generation):
        if self.busy and generation == self.generation and self.stage != 'tour':
            self.waiting_load = False
            self.generation += 1
            self.view.stop()
            self.errors.append('Browser: страница не ответила за 18 секунд')
            self.next_page()

    def loaded(self, ok):
        if not self.busy or not self.waiting_load:
            return
        self.waiting_load = False
        generation = self.generation
        if not ok:
            self.errors.append('Browser: страница недоступна: ' + self.view.url().toString())
            self.next_page()
        elif self.stage == 'search':
            QTimer.singleShot(1600, lambda: self.extract_search(generation, 0))
        else:
            self.view.page().runJavaScript(self.PAGE_SCRIPT, lambda data: self.page_result(generation, data))

    def extract_search(self, generation, attempt):
        if not self.busy or generation != self.generation:
            return
        self.view.page().runJavaScript(self.SEARCH_SCRIPT, lambda rows: self.search_result(generation, attempt, rows))

    def search_result(self, generation, attempt, rows):
        if not self.busy or generation != self.generation:
            return
        try:
            rows = json.loads(rows) if isinstance(rows, str) else []
        except ValueError:
            rows = []
        valid = []
        seen = set()
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            url = safe_web_url(str(row.get('url', '')))
            title = str(row.get('title', '')).strip()[:300]
            hostname = (urlparse(url).hostname or '').casefold()
            is_search_navigation = hostname == 'duckduckgo.com' or hostname.endswith('.duckduckgo.com')
            if url and title and url not in seen and not is_search_navigation:
                valid.append(Finding('Browser / DuckDuckGo', title, url, category='browser'))
                seen.add(url)
            if len(valid) >= max(self.limit, 15):
                break
        if not valid and attempt < 4:
            QTimer.singleShot(1000, lambda: self.extract_search(generation, attempt + 1))
            return
        if valid:
            self.findings.emit(valid)  # everything listed, not only what the spider touches
            self.urls = [finding.url for finding in valid[:2]]
            self.status.emit(f'Браузер: вижу {len(valid)} ссылок, паук собирает элементы')
            self.start_tour('search', self.next_page)
        else:
            self.errors.append('Browser: выдача не предоставила ссылок; возможна CAPTCHA или смена разметки')
            self.next_page()

    def page_result(self, generation, data):
        if not self.busy or generation != self.generation:
            return
        try:
            data = json.loads(data) if isinstance(data, str) else {}
        except ValueError:
            data = {}
        if isinstance(data, dict):
            url = safe_web_url(str(data.get('url', '')))
            if url:
                finding = Finding('Browser / Page', str(data.get('title') or url)[:300], url,
                                  str(data.get('summary') or '')[:500], 'browser')
                self.findings.emit([finding])
        self.start_tour('page', self.next_page)

    def start_tour(self, kind, callback):
        self.stage = 'tour'
        self.tour_kind = kind
        self.tour_count = 0
        self.empty_polls = 0
        self.poll_pending = False
        self.tour_started = time.monotonic()
        self.tour_callback = callback
        self.tour_timer.start()
        self.poll_targets()

    def poll_targets(self):
        if not self.busy or self.stage != 'tour':
            return
        if time.monotonic() - self.tour_started > 12:
            self.finish_tour()
            return
        if self.poll_pending:
            return
        self.poll_pending = True
        generation = self.generation
        script = self.targets_script.replace('__ZOOM__', str(self.view.zoomFactor())).replace('__SEARCH__', 'true' if self.tour_kind == 'search' else 'false')
        self.view.page().runJavaScript(script, lambda data: self.received_targets(generation, data))

    def received_targets(self, generation, payload):
        if not self.busy or generation != self.generation or self.stage != 'tour':
            return
        self.poll_pending = False
        try:
            data = json.loads(payload) if isinstance(payload, str) else {}
        except ValueError:
            data = {}
        rows = data.get('targets', []) if isinstance(data, dict) else []
        self.view.spider.set_targets(rows)
        if not self.view.spider.targets or all(target.key in self.view.spider.seen for target in self.view.spider.targets):
            self.empty_polls += 1
            if self.empty_polls >= 8:
                self.finish_tour()
        else:
            self.empty_polls = 0

    def capture_target(self, target):
        if not self.busy or self.stage != 'tour':
            return
        goal = min(self.limit, 4) if self.tour_kind == 'search' else 3
        if self.tour_count >= goal:
            return
        url = safe_web_url(str(target.get('url') or ''))
        text = str(target.get('text') or '').strip()
        if not url or not text:
            return
        source = 'Browser / DOM link' if target.get('kind') == 'link' else 'Browser / Text'
        self.findings.emit([Finding(source, text[:150], url, text[:350], 'browser')])
        self.tour_count += 1
        self.status.emit(f'Паук захватил: {text[:75]}')
        if self.tour_count >= goal:
            self.tour_timer.stop()
            self.view.spider.set_targets([])
            generation = self.generation
            QTimer.singleShot(1500, lambda: self.finish_tour() if generation == self.generation else None)
        elif self.tour_count % 2 == 0 and self.tour_kind != 'search':
            self.view.page().runJavaScript('window.scrollBy({top:innerHeight*.35,behavior:"smooth"})')

    def finish_tour(self):
        if not self.busy or self.stage != 'tour':
            return
        self.tour_timer.stop()
        self.stage = 'between-pages'
        callback, self.tour_callback = self.tour_callback, None
        self.view.spider.reset_page()
        if callback:
            callback()

    def next_page(self):
        if not self.busy:
            return
        if self.urls:
            url = self.urls.pop(0)
            self.status.emit('Браузер: изучаю ' + (urlparse(url).hostname or url))
            self.navigate(url, 'page')
        else:
            self.search_deadline.stop()
            self.tour_timer.stop()
            self.generation += 1
            self.busy = False
            self.stage = 'idle'
            self.view.setEnabled(True)
            self.view.spider.set_active(False)
            self.completed.emit(self.errors)

    def preview(self, url):
        if not self.busy and (url := safe_web_url(url)):
            self.view.load(QUrl(url))


class Swarm(QWidget):
    """One big spider and several small ones, each in its own off-the-record window."""
    findings = Signal(list)
    completed = Signal(list)
    status = Signal(str)

    BUDGET = 40000
    STAGGER = 1500  # ms between starts, so the search engine is not hit all at once

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.run_id = 0
        self.errors = []
        self.pending = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.leader = PrivateBrowser()
        layout.addWidget(self.leader, 3)
        self.minis_row = QGridLayout()
        self.minis_row.setContentsMargins(8, 0, 8, 6)
        layout.addLayout(self.minis_row, 2)
        self.minis = []
        self.titles = []
        self.view, self.profile = self.leader.view, self.leader.profile
        self.connect_browser(self.leader)

    def connect_browser(self, browser):
        browser.findings.connect(self.findings.emit)
        browser.status.connect(self.status.emit)
        browser.completed.connect(self.browser_completed)

    def ensure(self, count):
        while len(self.minis) < count:
            index = len(self.minis)
            box = QWidget()
            inner = QVBoxLayout(box)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(2)
            title = QLabel()
            title.setObjectName('eyebrow')
            browser = PrivateBrowser()
            browser.layout().setContentsMargins(0, 0, 0, 0)
            browser.address.hide()
            browser.note.hide()
            browser.view.setMinimumSize(150, 150)
            browser.view.setZoomFactor(.45)
            browser.view.spider.size_factor = .5
            inner.addWidget(title)
            inner.addWidget(browser, 1)
            self.connect_browser(browser)
            self.minis_row.addWidget(box, index // 3, index % 3)
            self.minis.append(browser)
            self.titles.append(title)

    def start(self, variants, limit):
        """``variants`` is a list of (label, search text); the first one goes to the big spider."""
        self.run_id += 1
        self.busy = True
        self.errors = []
        self.pending = len(variants)
        self.ensure(len(variants) - 1)
        for index, browser in enumerate(self.minis):
            used = index < len(variants) - 1
            browser.parentWidget().setVisible(used)
            if used:
                self.titles[index].setText(f'> {index + 2} / {variants[index + 1][0]}')
        browsers = [self.leader, *self.minis]
        for index, (browser, (_, text)) in enumerate(zip(browsers, variants)):
            if index == 0:
                browser.start(text, limit, self.BUDGET)
            else:
                run = self.run_id
                QTimer.singleShot(self.STAGGER * index, lambda b=browser, t=text, r=run: self.launch(b, t, limit, r))

    def launch(self, browser, text, limit, run):
        if self.busy and run == self.run_id:
            browser.start(text, limit, self.BUDGET)

    def browser_completed(self, errors):
        self.errors.extend(error for error in errors if error not in self.errors)
        self.pending -= 1
        if self.busy and self.pending <= 0:
            self.busy = False
            self.completed.emit(self.errors)

    def set_spiders_active(self, active):
        for browser in [self.leader, *self.minis]:
            if not active or browser.isVisibleTo(self):
                browser.view.spider.set_active(active)

    def preview(self, url):
        if not self.busy:
            self.leader.preview(url)

    def stop(self):
        for browser in [self.leader, *self.minis]:
            browser.view.stop()


class SearchThread(QThread):
    progress = Signal(str, int, int)
    findings = Signal(list)
    result = Signal(str, list, list)
    failed = Signal(str)

    def __init__(self, query, limit, subject='', parent=None):
        super().__init__(parent)
        self.query, self.limit, self.subject = query, limit, subject

    def run(self):
        try:
            kind, findings, errors = run_search(self.query, self.limit, subject=self.subject,
                progress_callback=self.progress.emit, findings_callback=self.findings.emit)
            self.result.emit(kind, findings, errors)
        except Exception as error:
            self.failed.emit(str(error))


class QualityThread(QThread):
    result = Signal(dict)

    def __init__(self, query, findings, provider='', model='', parent=None, subject=''):
        super().__init__(parent)
        self.query, self.findings, self.provider, self.model = query, findings, provider, model
        self.subject = subject

    def run(self):
        try:
            quality = analyse(self.query, self.findings, extract=True, subject=self.subject)
            if self.provider:
                try:
                    quality['llm'] = llm_review(quality, self.provider, self.model)
                except Exception as error:
                    quality['llm_error'] = type(error).__name__
        except Exception as error:
            quality = analyse(self.query, self.findings, subject=self.subject)
            quality['analysis_error'] = type(error).__name__
        self.result.emit(quality)


class UpdateThread(QThread):
    result = Signal(str, object)

    def run(self):
        try:
            release = check_release(APP_VERSION, 'gui')
            if not release:
                self.result.emit('Установлена последняя версия.', None)
            elif not getattr(sys, 'frozen', False):
                self.result.emit('Доступна ' + release['version'] + '. Для исходников: git pull; автоустановка работает в EXE.', None)
            else:
                self.result.emit('Обновление ' + release['version'] + ' загружается и проверяется…', None)
                self.result.emit('Обновление проверено. Приложение перезапустится после завершения поиска.', stage_update(release))
        except Exception as error:
            self.result.emit('Обновление недоступно: ' + type(error).__name__ + '. Текущая версия сохранена.', None)


class SpiderWindow(QMainWindow):
    def __init__(self, output=None, limit=5):
        super().__init__()
        self.setWindowTitle(f'OST Finder {APP_VERSION} · Spider')
        self.setMinimumSize(1040, 720)
        self.resize(1400, 900)
        self.output = output or default_output_dir()
        self.findings = {}
        self.errors = []
        self.busy = False
        self.thread = None
        self.quality_thread = None
        self.update_thread = None
        self.pending_update = None
        self.quality = None
        self.quality_started = False
        self.elapsed = QTimer(self)
        self.elapsed.timeout.connect(self.tick)
        self.elapsed.setInterval(250)
        self.setStyleSheet(STYLE)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 14, 20, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        brand = QLabel('OST FINDER')
        brand.setObjectName('brand')
        header.addWidget(brand)
        tag = QLabel(APP_VERSION)
        tag.setObjectName('eyebrow')
        header.addWidget(tag)
        header.addStretch()
        self.badge = QLabel('●  ГОТОВ К ПОИСКУ')
        self.badge.setObjectName('badge')
        header.addWidget(self.badge)
        for text, callback in [('Отчёты', self.open_reports), ('Браузер', self.toggle_browser)]:
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            header.addWidget(button)
        more = QToolButton()
        more.setText('Ещё ▾')
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        menu.addAction('Куда сохранять…', self.select_output)
        menu.addAction('Как искать', self.show_help)
        menu.addAction('Проверить обновления', self.check_updates)
        more.setMenu(menu)
        header.addWidget(more)
        layout.addLayout(header)

        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText('@username, example.com, email, IP или тема поиска…')
        self.query.setAccessibleName('Поисковый запрос')
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.start_search)
        search.addWidget(self.query, 1)
        self.subject = QComboBox()
        self.subject.addItems(['Авто', 'Человек', 'Тема'])
        self.subject.setMinimumWidth(170)
        self.subject.setAccessibleName('Что ищем')
        self.subject.setToolTip('Что ищем. «Авто» определяет по словам запроса; можно выбрать вручную.')
        self.query.textChanged.connect(self.show_guess)
        search.addWidget(self.subject)
        self.options_button = QToolButton()
        self.options_button.setText('Параметры')
        self.options_button.setCheckable(True)
        search.addWidget(self.options_button)
        self.search_button = QPushButton('Найти')
        self.search_button.setObjectName('primary')
        self.search_button.clicked.connect(self.start_search)
        search.addWidget(self.search_button)
        layout.addLayout(search)

        self.options_panel = QFrame()
        self.options_panel.setObjectName('options')
        panel = QVBoxLayout(self.options_panel)
        panel.setContentsMargins(12, 12, 12, 12)
        self.context = QLineEdit()
        self.context.setPlaceholderText('Контекст для отсечения тёзок: компания, город, профессия (необязательно)')
        self.context.returnPressed.connect(self.start_search)
        panel.addWidget(self.context)
        options = QHBoxLayout()
        self.limit = QSpinBox()
        self.limit.setRange(1, 25)
        self.limit.setValue(limit)
        self.limit.setPrefix('Лимит: ')
        self.limit.setToolTip('Максимальное число результатов на источник')
        options.addWidget(self.limit)
        self.spiders = QSpinBox()
        self.spiders.setRange(1, 6)
        self.spiders.setValue(4)
        self.spiders.setPrefix('Пауки: ')
        self.spiders.setToolTip('Сколько анонимных окон ищут одновременно: один большой паук и маленькие')
        options.addWidget(self.spiders)
        self.llm_provider = QComboBox()
        self.llm_provider.addItems(['Без LLM · 0 запросов', 'Ollama · локально', 'OpenRouter · отправка выдержек'])
        options.addWidget(self.llm_provider)
        self.llm_model = QLineEdit()
        self.llm_model.setPlaceholderText('Модель для LLM (1 запрос на поиск)')
        self.llm_model.setEnabled(False)
        self.llm_provider.currentIndexChanged.connect(lambda index: self.llm_model.setEnabled(index > 0))
        options.addWidget(self.llm_model, 1)
        panel.addLayout(options)
        self.save_enabled = QCheckBox('Сохранять отчёты на этом компьютере')
        self.save_enabled.setChecked(True)
        self.save_enabled.setToolTip('Снимите флажок, чтобы запрос и результаты оставались только в памяти приложения.')
        panel.addWidget(self.save_enabled)
        self.auto_update = QCheckBox('Обновлять приложение автоматически (перезапуск после поиска)')
        self.auto_update.setChecked(auto_updates_enabled())
        self.auto_update.toggled.connect(self.change_auto_updates)
        panel.addWidget(self.auto_update)
        self.options_panel.hide()
        self.options_button.toggled.connect(self.options_panel.setVisible)
        layout.addWidget(self.options_panel)

        stats = QHBoxLayout()
        stats.setSpacing(6)
        self.found_label = self.metric(stats, 'ССЫЛОК', '00')
        self.sources_label = self.metric(stats, 'ИСТОЧНИКОВ', '0 / 0')
        self.time_label = self.metric(stats, 'ВРЕМЯ', '00:00')
        stats.addStretch()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText('Фильтр по найденному (Ctrl+F)')
        self.filter.setAccessibleName('Фильтр результатов')
        self.filter.setClearButtonEnabled(True)
        self.filter.setFixedWidth(280)
        self.filter.textChanged.connect(self.apply_filter)
        stats.addWidget(self.filter)
        layout.addLayout(stats)

        self.warning = QLabel()
        self.warning.setObjectName('warning')
        self.warning.setWordWrap(True)
        self.warning.hide()
        layout.addWidget(self.warning)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.tabs = QTabWidget()
        self.tree = ResultsList()
        self.tree.empty_text = 'Введите запрос и нажмите Enter.\nПравая кнопка по результату — открыть или скопировать ссылку.'
        self.tree.itemActivated.connect(self.preview_item)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.result_menu)
        self.tabs.addTab(self.tree, 'Результаты · 0')
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        self.tabs.addTab(self.log, 'Журнал источников')
        self.quality_view = QTextBrowser()
        self.quality_view.setReadOnly(True)
        self.quality_view.setOpenLinks(False)
        self.quality_view.anchorClicked.connect(lambda url: self.open_preview(url.toString()))
        self.tabs.addTab(self.quality_view, 'Качество и сводка')
        layout.addWidget(self.tabs, 1)

        self.status = QLabel('Двойной щелчок по результату откроет его в приватном браузере.')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        QShortcut(QKeySequence('Ctrl+L'), self, self.focus_query)
        QShortcut(QKeySequence('Ctrl+F'), self, self.filter.setFocus)
        copy = QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), self.tree, self.copy_link)
        copy.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.browser = Swarm()
        self.dock = QDockWidget('ПРИВАТНЫЙ БРАУЗЕР  /  SPIDER', self)
        self.dock.setObjectName('privateBrowserDock')
        self.dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetFloatable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.dock.setWidget(self.browser)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.resizeDocks([self.dock], [465], Qt.Orientation.Horizontal)
        self.dock.hide()
        self.query.setFocus()
        self.browser.findings.connect(self.add_findings)
        self.browser.status.connect(self.browser_status)
        self.browser.completed.connect(self.browser_done)
        self.log_line('Система готова. Cookies и история браузера — только в памяти; отчёты сохраняются на диск.')

    def change_auto_updates(self, enabled):
        try:
            set_auto_updates(enabled)
        except OSError:
            self.log_line('Не удалось сохранить настройку обновлений.')

    def check_updates(self):
        if self.update_thread and self.update_thread.isRunning():
            return
        self.update_thread = UpdateThread(self)
        self.update_thread.result.connect(self.update_result)
        self.update_thread.finished.connect(self.apply_pending_update)
        self.update_thread.start()
        self.log_line('Проверяю публичный релиз OST Finder…')

    def update_result(self, message, staged):
        self.log_line(message)
        self.status.setText(message)
        if staged:
            self.pending_update = staged

    def apply_pending_update(self):
        if not self.pending_update or self.busy or (self.update_thread and self.update_thread.isRunning()):
            return
        try:
            schedule_install(self.pending_update)
            self.pending_update = None
            self.close()
        except OSError as error:
            self.log_line('Не удалось запустить установку: ' + type(error).__name__)

    @staticmethod
    def metric(layout, caption, value):
        label = QLabel(caption)
        label.setObjectName('eyebrow')
        layout.addWidget(label)
        metric = QLabel(value)
        metric.setObjectName('metric')
        layout.addWidget(metric)
        layout.addSpacing(14)
        return metric

    def chosen_subject(self):
        return ['', 'person', 'thing'][self.subject.currentIndex()]

    def show_guess(self, text):
        """Say what «Авто» makes of the query while it is being typed."""
        label = 'Авто'
        if text.strip():
            try:
                plan = parse_query(text.strip())
            except ValueError:
                plan = None
            if plan:
                kind = detect_query_type(plan.target)
                names = {'email': 'почта', 'domain': 'домен', 'ip': 'IP-адрес', 'username': 'ник'}
                label += ' → ' + names.get(kind, 'человек' if plan.subject == 'person' else 'тема')
        self.subject.setItemText(0, label)

    def focus_query(self):
        self.query.setFocus()
        self.query.selectAll()

    def apply_filter(self, text=None):
        total = self.tree.topLevelItemCount()
        shown = self.tree.apply_filter(self.filter.text())
        self.tabs.setTabText(0, f'Результаты · {shown} из {total}' if shown != total else f'Результаты · {total}')

    def result_menu(self, position):
        item = self.tree.itemAt(position)
        if not item:
            return
        self.tree.setCurrentItem(item)
        url = item.data(0, URL_ROLE)
        menu = QMenu(self)
        preview = menu.addAction('Открыть в приватном браузере', lambda: self.open_preview(url))
        preview.setEnabled(not self.busy)
        menu.addAction('Открыть в обычном браузере', lambda: self.open_external(url))
        menu.addAction('Копировать ссылку\tCtrl+C', self.copy_link)
        menu.exec(self.tree.viewport().mapToGlobal(position))

    def copy_link(self):
        item = self.tree.currentItem()
        if item:
            QApplication.clipboard().setText(item.data(0, URL_ROLE))
            self.status.setText('Ссылка скопирована.')

    def open_external(self, url):
        if url := safe_web_url(url):
            QDesktopServices.openUrl(QUrl(url))

    def open_preview(self, url):
        if not self.busy and safe_web_url(url):
            self.dock.show()
            self.browser.preview(url)

    def show_source_warnings(self):
        reasons = {'SourceBlocked': 'проверка на бота', 'SourceOffTopic': 'ответ не по теме',
                   'time budget exceeded (40s), partial results retained': 'не все пауки уложились в 40 секунд, часть результатов сохранена'}
        parts = []
        for error in self.errors:
            source, _, reason = error.partition(': ')
            source = {'Browser': 'Браузер', 'DuckDuckGo': 'DuckDuckGo (прямой запрос)'}.get(source, source)
            parts.append(f'{source} — {reasons.get(reason, reason or "недоступен")}')
        self.warning.setText('Не все источники ответили: ' + '; '.join(dict.fromkeys(parts)))
        self.warning.setVisible(bool(parts))

    def log_line(self, value):
        self.log.appendPlainText(time.strftime('%H:%M:%S') + '  ' + value)

    def start_search(self):
        if self.busy:
            return
        query = self.query.text().strip()
        if not query:
            self.query.setFocus()
            self.status.setText('Введите @ник, домен, email, IP или обычный поисковый запрос.')
            return
        if self.context.text().strip():
            query += ' | ' + self.context.text().strip()
        try:
            plan = parse_query(query, self.chosen_subject())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.current_query = query
        self.search_subject = self.chosen_subject()
        self.quality = None
        self.quality_started = False
        self.quality_view.clear()
        self.search_provider = ['', 'ollama', 'openrouter'][self.llm_provider.currentIndex()]
        self.search_model = self.llm_model.text().strip()
        self.should_save = self.save_enabled.isChecked()
        self.query_type = 'text'
        self.findings = {}
        self.errors = []
        self.tree.clear()
        self.tree.empty_text = 'Ищу по открытым источникам…'
        self.filter.clear()
        self.warning.hide()
        self.progress.show()
        self.log.clear()
        self.started = time.monotonic()
        self.busy = True
        self.network_finished = False
        self.browser_finished = False
        self.search_button.setEnabled(False)
        self.options_button.setChecked(False)
        self.query.setEnabled(False)
        self.subject.setEnabled(False)
        self.context.setEnabled(False)
        self.llm_provider.setEnabled(False)
        self.llm_model.setEnabled(False)
        self.limit.setEnabled(False)
        self.spiders.setEnabled(False)
        self.tree.setSortingEnabled(False)
        self.badge.setText('●  ПАУК ИЩЕТ')
        self.found_label.setText('00')
        self.tabs.setTabText(0, 'Результаты · 0')
        self.sources_label.setText('0 / …')
        self.progress.setValue(0)
        self.log_line('Запрос: ' + query)
        self.elapsed.start()
        self.dock.show()
        self.thread = SearchThread(query, self.limit.value(), self.search_subject, self)
        self.thread.progress.connect(self.source_progress)
        self.thread.findings.connect(self.add_findings)
        self.thread.result.connect(self.network_done)
        self.thread.failed.connect(self.network_error)
        self.thread.finished.connect(self.maybe_finish)
        self.thread.start()
        variants = search_variants(plan, detect_query_type(plan.target), self.spiders.value())
        self.resizeDocks([self.dock], [700 if len(variants) > 1 else 465], Qt.Orientation.Horizontal)
        self.log_line(f'Понял запрос как: {"человек" if plan.subject == "person" else "тема"}. Пауков: {len(variants)}.')
        for label, text in variants:
            self.log_line(f'  паук «{label}»: {text}')
        self.browser.start(variants, self.limit.value())

    def add_findings(self, findings):
        for finding in findings:
            url = safe_web_url(finding.url)
            key = (url, finding.title.casefold())
            if not url:
                continue
            if key in self.findings:
                if finding.summary and not self.findings[key].summary:
                    self.findings[key].summary = finding.summary
                continue
            finding.url = url
            self.findings[key] = finding
            item = make_item(finding.source, finding.title, url, finding.summary)
            item.setToolTip(TITLE, url)
            self.tree.addTopLevelItem(item)
        self.found_label.setText(f'{len(self.findings):02}')
        self.apply_filter()

    def source_progress(self, message, done, total):
        self.sources_label.setText(f'{done} / {total}')
        self.progress.setValue(round(done / total * 100) if total else 0)
        if message.startswith('Checked '):
            self.log_line('Проверен источник: ' + message.removeprefix('Checked '))

    def browser_status(self, message):
        self.status.setText(message)
        self.log_line(message)

    def network_done(self, kind, findings, errors):
        self.query_type = kind
        self.add_findings(findings)
        self.errors.extend(errors)
        self.network_finished = True
        self.maybe_finish()

    def network_error(self, error):
        self.errors.append('Search: ' + error)
        self.network_finished = True
        self.maybe_finish()

    def browser_done(self, errors):
        self.errors.extend(errors)
        self.browser_finished = True
        self.maybe_finish()
        if self.busy:
            self.browser.set_spiders_active(True)
            self.status.setText('Браузер проверен. Ожидаю ответы остальных источников…')

    def maybe_finish(self):
        if not self.busy or not self.network_finished or not self.browser_finished or (self.thread and self.thread.isRunning()):
            return
        if not self.quality_started:
            self.quality_started = True
            self.status.setText('Проверяю совпадения, очищаю страницы и составляю сводку…')
            self.quality_thread = QualityThread(self.current_query, list(self.findings.values()),
                getattr(self, 'search_provider', ''), getattr(self, 'search_model', ''), self,
                getattr(self, 'search_subject', ''))
            self.quality_thread.result.connect(self.quality_done)
            self.quality_thread.finished.connect(self.maybe_finish)
            self.quality_thread.start()
            return
        if self.quality is None or (self.quality_thread and self.quality_thread.isRunning()):
            return
        self.busy = False
        self.browser.set_spiders_active(False)
        self.elapsed.stop()
        self.tick()
        self.query.setEnabled(True)
        self.subject.setEnabled(True)
        self.context.setEnabled(True)
        self.llm_provider.setEnabled(True)
        self.llm_model.setEnabled(self.llm_provider.currentIndex() > 0)
        self.limit.setEnabled(True)
        self.spiders.setEnabled(True)
        self.search_button.setEnabled(True)
        self.tree.setSortingEnabled(False)
        self.badge.setText('●  ПОИСК ЗАВЕРШЁН')
        self.progress.hide()
        self.show_source_warnings()
        for error in self.errors:
            self.log_line('Недоступен источник: ' + error)
        try:
            if getattr(self, 'should_save', self.save_enabled.isChecked()):
                json_path, md_path = save_reports(self.current_query, self.query_type, list(self.findings.values()), self.errors, self.output, self.quality)
                self.log_line('JSON: ' + str(json_path.resolve()))
                self.log_line('Markdown: ' + str(md_path.resolve()))
                storage = 'Отчёты сохранены локально.'
            else:
                storage = 'Результаты только в памяти; отчёты не сохранены.'
            self.status.setText(f'Найдено {len(self.quality["results"])} уникальных страниц. {storage}')
        except OSError as error:
            self.status.setText('Не удалось сохранить отчёт. Выберите другую папку кнопкой «Куда сохранять…».')
            self.log_line('Ошибка сохранения: ' + str(error))
        self.query.setFocus()
        QTimer.singleShot(0, self.apply_pending_update)

    def quality_done(self, quality):
        self.quality = quality
        self.quality_view.setHtml(html_report(quality))
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        self.tree.empty_text = 'Ничего не найдено. Попробуйте другие слова или уточните контекст в «Параметрах».'
        for row in quality['results']:
            if row['filtered']:
                continue
            item = make_item(', '.join(row['sources']), row['title'], row['url'],
                             row['excerpt'], f"балл {row['evidence_score']}")
            item.setToolTip(TITLE, '\n'.join([row['url'], row['excerpt'][:600], *row['warnings']]))
            self.tree.addTopLevelItem(item)
        for row in quality['shortcuts']:
            self.tree.addTopLevelItem(make_item('Ярлык поиска', row['title'], row['url'],
                                                'Откроет поиск на сайте источника', 'ярлык'))
        self.apply_filter()
        self.log_line(f'Качество: {len(quality["results"])} страниц, объединено повторов: {quality["duplicates_merged"]}.')
        if quality.get('llm_error'):
            self.log_line('LLM-анализ недоступен: ' + quality['llm_error'] + '; локальная сводка готова.')

    def tick(self):
        elapsed = int(time.monotonic() - self.started)
        self.time_label.setText(f'{elapsed // 60:02}:{elapsed % 60:02}')

    def preview_item(self, item, column):
        del column
        self.open_preview(item.data(0, URL_ROLE))

    def open_reports(self):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output.resolve())))
        except OSError as error:
            self.status.setText('Не удалось открыть папку: ' + str(error))

    def toggle_browser(self):
        # Hiding during a search would starve the spider of page geometry.
        if self.dock.isVisible() and not self.busy:
            self.dock.hide()
        else:
            self.dock.show()

    def select_output(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка для JSON и Markdown отчётов', str(self.output.resolve()))
        if folder:
            self.output = Path(folder)
            self.log_line('Папка отчётов: ' + folder)

    def show_help(self):
        QMessageBox.information(self, 'Как искать',
            '@username — публичные профили и репозитории\n'
            'example.com — домен, DNS, RDAP, сертификаты и веб\n'
            'name@example.com — публичные упоминания\n'
            '8.8.8.8 — IP, RDAP, reverse DNS и urlscan\n'
            'Любая тема — поиск по открытым источникам\n\n'
            'ФИО | компания город — поиск с контекстом против тёзок.\n'
            'Контекст также можно ввести в отдельное поле под запросом.\n'
            'Вкладка «Качество и сводка» — совпадения, выдержки, даты и расхождения.\n'
            'Балл свидетельств не доказывает истинность или личность.\n'
            'Без LLM ключи не нужны. Ollama/OpenRouter: один запрос, до 12 выдержек.\n'
            'OpenRouter получает запрос и выдержки; ключ — OST_OPENROUTER_KEY.\n'
            'Снимите «Сохранять отчёты», чтобы не записывать запрос и результаты.\n\n'
            'Двойной щелчок или Enter — просмотр в приватном браузере.\n'
            'Двойной щелчок по заголовку браузера — отдельное маленькое окно.\n\n'
            'Паук собирает ссылки и сведения с двух найденных страниц.\n'
            'CAPTCHA и недоступные сайты отмечаются в журнале.\n'
            'Инкогнито не скрывает IP. Cookies не сохраняются, отчёты — сохраняются.')

    def closeEvent(self, event):
        if self.busy or (self.update_thread and self.update_thread.isRunning()):
            self.status.setText('Поиск ещё выполняется. После завершения окно можно закрыть.')
            event.ignore()
            return
        self.browser.stop()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description='OST Finder Spider — desktop OSINT')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--limit', type=int, default=5)
    parser.add_argument('--version', action='version', version='OST Finder Spider ' + APP_VERSION)
    parser.add_argument('--no-auto-update', action='store_true')
    parser.add_argument('--update-healthcheck', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.update_healthcheck:
        from updater import healthcheck_gui
        return healthcheck_gui()
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName('OST Finder Spider')
    app.setOrganizationName('OST Finder')
    app.setFont(QFont('Segoe UI', 10))
    window = SpiderWindow(args.output, max(1, min(args.limit, 25)))
    window.show()
    if getattr(sys, 'frozen', False) and not args.no_auto_update and auto_updates_enabled():
        QTimer.singleShot(1500, window.check_updates)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
