"""Traces reçues du SAV : tableau actualisé sur l'accueil."""
from datetime import datetime, timedelta
import re
import threading
import tkinter as tk
from tkinter import messagebox
from tkinter import font as tkfont
import unicodedata

import customtkinter as ctk

from Models import trace_inbox
from Models.report_storage import desktop_reports_dir
from Models.trace_import import ImportCancelled
from Widgets.ui_theme import UI_COLORS


REFRESH_MS = 60_000
_SHOWN = 200
_ROW, _DAY = 48, 30
_DELETE = 32  # bouton corbeille de chaque ligne
_ERROR = '#ff6666'
_DAYS = ('Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche')
_MONTHS = ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
           'septembre', 'octobre', 'novembre', 'décembre')
_NAME = re.compile(r'(.+?)_(\d{4})-(\d\d)-(\d\d)_au_(\d{4})-(\d\d)-(\d\d)\.zip', re.IGNORECASE)


def _plain(text):
    """Recherche sans tenir compte des accents ni des majuscules."""
    return ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))


def _day_label(day, today):
    date = f'{day.day} {_MONTHS[day.month - 1]}' + (f' {day.year}' if day.year != today.year else '')
    if day == today:
        return f"Aujourd'hui · {date}"
    if day == today - timedelta(days=1):
        return f'Hier · {date}'
    return f'{_DAYS[day.weekday()]} {date}'


def _describe(name):
    """Nom MekaGyver : trace et période couverte. Les autres noms restent tels quels."""
    match = _NAME.fullmatch(name)
    if not match:
        return name
    trace, y1, m1, d1, y2, m2, d2 = match.groups()
    if (y1, m1, d1) == (y2, m2, d2):
        return f'{trace}  ·  trace du {d1}/{m1}/{y1}'
    return f'{trace}  ·  trace du {d1}/{m1}/{y1} au {d2}/{m2}/{y2}'


def _size(size):
    return f'{size / 1048576:.1f} Mio'.replace('.', ',') if size >= 104858 else f'{max(1, round(size / 1024))} Kio'


def px(value, scale):
    return round(value * scale)


class TraceInboxPanel:
    """Les échanges passent par un worker ; seule la file UI de la vue touche Tk."""

    def __init__(self, view, parent, on_fetch):
        self.view = view
        self.on_fetch = on_fetch
        self.inbox = trace_inbox.Inbox()
        self.uploads = []
        self.history = set()
        self.password = None
        self.message = ''
        self.busy = False
        self.refreshing = False
        self.cancel = threading.Event()
        self.checked_at = None
        self.purged = 0
        self._status_note = ''
        self._purge_failed = None
        self.active = None
        self._job = None
        self._only_new = False
        self._rows = []
        self._days = []
        self._folded = set()
        self._current = None
        self._form = None
        self._images = {}
        self._fonts = {}
        self.frame = ctk.CTkFrame(parent, fg_color=UI_COLORS['panel'], corner_radius=12,
                                  border_width=1, border_color='#283649')
        header = ctk.CTkFrame(self.frame, fg_color='transparent')
        header.pack(fill='x', padx=16, pady=(12, 8))
        ctk.CTkLabel(header, text='Traces reçues du SAV', font=('Segoe UI', 16, 'bold'), height=28,
                     text_color=UI_COLORS['text']).pack(side='left')
        self._badge = ctk.CTkLabel(header, text='', height=20, corner_radius=10,
                                   font=('Segoe UI', 11, 'bold'), fg_color=UI_COLORS['selected'],
                                   text_color=UI_COLORS['selected_text'])
        self._refresh_button = ctk.CTkButton(header, text='Actualiser', width=88, height=28,
            font=('Segoe UI', 12), fg_color=UI_COLORS['control'], hover_color=UI_COLORS['hover'],
            text_color=UI_COLORS['text'], command=self.refresh)
        self._refresh_button.pack(side='right')
        self._clear_button = ctk.CTkButton(header, text='Tout supprimer', width=110, height=28,
            font=('Segoe UI', 12), fg_color=UI_COLORS['control'], hover_color='#7a2a2a',
            text_color=UI_COLORS['text'], command=self._delete_all)
        self._clear_button.pack(side='right', padx=(0, 8))
        self._filters = ctk.CTkFrame(header, fg_color='transparent')
        self._filter = ctk.CTkSegmentedButton(self._filters, values=['Toutes', 'Nouvelles'], height=28,
            font=('Segoe UI', 12), fg_color=UI_COLORS['surface'], unselected_color=UI_COLORS['surface'],
            unselected_hover_color=UI_COLORS['hover'], selected_color=UI_COLORS['selected'],
            selected_hover_color=UI_COLORS['selected_hover'], text_color=UI_COLORS['text'],
            command=self._filter_changed)
        self._filter.set('Toutes')
        self._filter.pack(side='right', padx=8)
        self._search = ctk.CTkEntry(self._filters, width=190, height=28, font=('Segoe UI', 12),
            placeholder_text='Rechercher une pharmacie…', fg_color=UI_COLORS['surface'],
            border_color=UI_COLORS['border'], border_width=1, text_color=UI_COLORS['text'],
            placeholder_text_color=UI_COLORS['dim'])
        self._search.pack(side='right')
        self._search.bind('<KeyRelease>', self._search_changed)
        self._search.bind('<Escape>', self._clear_search)
        footer = ctk.CTkFrame(self.frame, fg_color='transparent')
        footer.pack(side='bottom', fill='x', padx=16, pady=(4, 8))
        self._status = ctk.CTkLabel(footer, text='', anchor='w', height=18,
                                    font=('Segoe UI', 11), text_color=UI_COLORS['muted'])
        self._status.pack(side='left')
        self._body = ctk.CTkFrame(self.frame, fg_color='transparent')
        self._body.pack(fill='both', expand=True, padx=(2, 4))
        # Un seul canvas : défilement fluide, quel que soit le nombre d'envois.
        self._columns = tk.Canvas(self._body, height=1, bg=UI_COLORS['panel'], highlightthickness=0, bd=0)
        self._canvas = tk.Canvas(self._body, width=1, height=1, bg=UI_COLORS['panel'],
                                 highlightthickness=0, bd=0, takefocus=1)
        self._scrollbar = ctk.CTkScrollbar(self._body, width=12, height=24, command=self._canvas.yview,
            fg_color='transparent', button_color=UI_COLORS['control'],
            button_hover_color=UI_COLORS['hover'])
        self._canvas.configure(yscrollcommand=self._scrolled)
        self._body.grid_columnconfigure(0, weight=1)
        self._body.grid_rowconfigure(1, weight=1)
        self._columns.grid(row=0, column=0, sticky='ew')
        self._canvas.grid(row=1, column=0, sticky='nsew')
        self._canvas.bind('<Configure>', lambda event: self._draw())
        self._canvas.bind('<Motion>', self._hover)
        self._canvas.bind('<Leave>', lambda event: self._highlight(None))
        self._canvas.bind('<Button-1>', self._click)
        self._canvas.bind('<Double-Button-1>', lambda event: self._open(self._row_at(event)))
        self._canvas.bind('<MouseWheel>', self._wheel)
        self._canvas.bind('<Up>', lambda event: self._move(-1))
        self._canvas.bind('<Down>', lambda event: self._move(1))
        self._canvas.bind('<Return>', lambda event: self._open(self._current))
        self._render()

    # ----- Surveillance -----

    def start(self):
        """Relevé immédiat puis chaque minute, si le mot de passe est déjà connu."""
        self.password = trace_inbox.load_password()
        self._render()
        if self.password:
            self.refresh()

    def close(self):
        self.cancel.set()
        if self._job is not None:
            self.view.after_cancel(self._job)
            self._job = None
        self.frame.destroy()

    def refresh(self):
        if self._job is not None:
            self.view.after_cancel(self._job)
            self._job = None
        if self.refreshing or not self.password or self.cancel.is_set():
            return
        self.refreshing = True
        self._render()
        threading.Thread(target=self._refresh, args=(self.password,),
                         name='Relevé du SAV', daemon=True).start()

    def _refresh(self, password):
        uploads, error, refused, purged = None, '', False, 0
        try:
            uploads = self.inbox.refresh(password, self.cancel)
            error, gone = self._purge(uploads, password)
            uploads = [upload for upload in uploads if upload.path not in gone]
            purged = len(gone)
        except ImportCancelled:
            return
        except trace_inbox.PasswordRefused as exc:
            error, refused = str(exc), True
        except Exception as exc:
            error = str(exc)
        self.view.post_ui(self._refreshed, uploads, trace_inbox.load_history(), error, refused, password,
                          purged)

    def _purge(self, uploads, password):
        """Supprime les envois de plus de 7 jours (thread du relevé) ; nouvel essai une heure après un échec."""
        old = trace_inbox.expired(uploads)
        if not old or (self._purge_failed and datetime.now() - self._purge_failed < timedelta(hours=1)):
            return '', set()
        try:
            try:
                trace_inbox.purge(old, password, self.cancel)
            finally:
                self.inbox.forget(old)
        except trace_inbox.InboxError as exc:
            self._purge_failed = datetime.now()
            return f'Nettoyage du serveur impossible : {exc}', set()
        self._purge_failed = None
        return '', {upload.path for upload in old}

    def _refreshed(self, uploads, history, error, refused, password, purged=0):
        self.refreshing = False
        self.purged = purged
        if self.cancel.is_set():
            return
        self.history = history
        self.message = error
        if uploads is not None:
            self.uploads = uploads
            self.checked_at = datetime.now()
            if password != trace_inbox.load_password():
                try:
                    trace_inbox.save_password(password)
                except OSError as exc:
                    self.message = f'Mot de passe non mémorisé : {exc}'
        if refused:
            self.password = None
        else:
            self._job = self.view.after(REFRESH_MS, self.refresh)
        self._render()

    def set_busy(self, busy):
        if busy == self.busy:
            return
        self.busy = busy
        if not busy:
            self.active = None
            self.history = trace_inbox.load_history() if self.password else self.history
        self._render()

    # ----- Filtres et état -----

    def _filter_changed(self, value):
        self._only_new = value == 'Nouvelles'
        self._canvas.yview_moveto(0)
        self._draw()

    def _search_changed(self, event=None):
        self._canvas.yview_moveto(0)
        self._draw()

    def _clear_search(self, event=None):
        self._search.delete(0, 'end')
        self._search_changed()
        self._canvas.focus_set()
        return 'break'

    def _is_new(self, upload):
        return upload.path not in self.history

    def _matching(self):
        words = _plain(self._search.get()).split()
        return [upload for upload in self.uploads
                if (not self._only_new or self._is_new(upload))
                and all(word in _plain(f'{upload.pharmacy} {upload.name}') for word in words)]

    def _render(self):
        connected = bool(self.password)
        self._refresh_button.configure(state='disabled' if self.refreshing or not connected else 'normal')
        self._clear_button.configure(state='disabled' if self.busy or self.refreshing or not connected
                                     or not self.uploads else 'normal')
        if self.message:
            status, color = self.message, _ERROR
        elif self.refreshing and self.checked_at is None:
            status, color = 'Lecture du serveur…', UI_COLORS['accent']
        elif not connected:
            status, color = 'Connexion au serveur FTPS du SAV', UI_COLORS['muted']
        else:
            count = len(self.uploads)
            status = f'{count} envoi{"s" if count > 1 else ""} sur le serveur'
            if self.checked_at is not None:
                status += f'  ·  actualisé à {self.checked_at:%H:%M}'
            if self.purged:
                status += (f'  ·  {self.purged} envoi{"s" if self.purged > 1 else ""} de plus de 7 jours'
                           f' supprimé{"s" if self.purged > 1 else ""} du serveur')
            if self._status_note:
                status += f'  ·  {self._status_note}'
            color = UI_COLORS['muted']
        self._status.configure(text=status, text_color=color)
        new = sum(map(self._is_new, self.uploads)) if connected else 0
        if new:
            self._badge.configure(text=f'{new} nouvelle{"s" if new > 1 else ""}')
            self._badge.pack(side='left', padx=10)
        else:
            self._badge.pack_forget()
        if connected:
            self._filters.pack(side='right')
            if self._form is not None:
                self._form.destroy()
                self._form = None
        else:
            self._filters.pack_forget()
            if self._form is None:
                self._password_form()
        self._draw()

    def _password_form(self):
        form = self._form = ctk.CTkFrame(self._body, fg_color='transparent')
        form.place(relx=.5, rely=.5, anchor='center')
        ctk.CTkLabel(form, text='Mot de passe FTPS du SAV (mekalab.net)',
                     font=('Segoe UI', 13), text_color=UI_COLORS['text']).pack(pady=(0, 4))
        line = ctk.CTkFrame(form, fg_color='transparent')
        line.pack()
        entry = self._entry = ctk.CTkEntry(line, show='●', width=240, height=30,
            fg_color=UI_COLORS['surface'], border_color=UI_COLORS['border'], border_width=1)
        entry.pack(side='left')

        def submit(event=None):
            if entry.get():
                self.password, self.message = entry.get(), ''
                self.refresh()

        entry.bind('<Return>', submit)
        ctk.CTkButton(line, text='Se connecter', width=110, height=30, fg_color=UI_COLORS['accent'],
            hover_color=UI_COLORS['accent_hover'], text_color=UI_COLORS['accent_text'],
            command=submit).pack(side='left', padx=(8, 0))
        ctk.CTkLabel(form, text='Mémorisé chiffré pour ce compte Windows.',
                     font=('Segoe UI', 11), text_color=UI_COLORS['muted']).pack(pady=(4, 0))

    # ----- Tableau -----

    def _font(self, size, weight='normal'):
        key = (round(size * self._scale), weight)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(root=self._canvas, family='Segoe UI', size=-key[0], weight=weight)
        return self._fonts[key]

    def _fit(self, text, font, width):
        if font.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if font.measure(text[:middle] + '…') <= width:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip() + '…'

    def _box(self, x, y, width, height, color, background, tags):
        """Rectangle arrondi lissé ; angles droits si Pillow est absent."""
        try:
            from PIL import Image, ImageDraw, ImageTk
        except ImportError:
            self._canvas.create_rectangle(x, y, x + width, y + height, fill=color, width=0, tags=tags)
            return
        key = (width, height, color, background)
        if key not in self._images:
            picture = Image.new('RGB', (width * 4, height * 4), background)
            ImageDraw.Draw(picture).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1),
                radius=round(24 * self._scale), fill=color)
            self._images[key] = ImageTk.PhotoImage(
                picture.resize((width, height), Image.Resampling.LANCZOS), master=self._canvas)
        self._canvas.create_image(x, y, anchor='nw', image=self._images[key], tags=tags)

    def _draw(self):
        canvas, columns = self._canvas, self._columns
        position, selected = canvas.yview()[0], self._rows[self._current][0].path if self._current is not None else None
        canvas.delete('all')
        columns.delete('all')
        self._rows, self._days, self._current = [], [], None
        scale = self._canvas_scale()
        width = canvas.winfo_width()
        shown = self._matching() if self.password else []
        columns.configure(height=px(26, scale) if shown else 1)
        if not self.password or width < 50:
            canvas.configure(scrollregion=(0, 0, 1, 1))
            return
        if not shown:
            self._draw_empty(width)
            return
        right = width - px(12, scale)
        delete = px(_DELETE, scale)
        button = px(84, scale) + delete + px(8, scale)
        # Colonnes calées à droite ; la pharmacie prend la place restante.
        self._x = x = dict(dot=px(20, scale), name=px(36, scale), action=right - button,
                           delete=right - delete,
                           state=right - button - px(112, scale), size=right - button - px(132, scale),
                           time=right - button - px(268, scale))
        small = self._font(11, 'bold')
        for text, key, anchor in (('Pharmacie / trace', 'name', 'w'), ('Reçue à', 'time', 'w'),
                                  ('Taille', 'size', 'e'), ('État', 'state', 'w')):
            columns.create_text(x[key], px(12, scale), text=text, anchor=anchor, font=small,
                                fill=UI_COLORS['dim'])
        columns.create_line(px(14, scale), px(25, scale), right, px(25, scale), fill='#283649')
        y, day, today = 0, None, datetime.now().date()
        listed = shown[:_SHOWN]
        for upload in listed:
            if upload.moment.date() != day:
                day = upload.moment.date()
                self._draw_day(day, today, y, [item for item in listed if item.moment.date() == day])
                y += px(_DAY, scale)
            if self._is_folded(day, today):
                continue
            self._rows.append((upload, y, y + px(_ROW, scale)))
            self._draw_row(len(self._rows) - 1)
            y += px(_ROW, scale)
        if len(shown) > _SHOWN:
            canvas.create_text(width // 2, y + px(16, scale), font=self._font(11), fill=UI_COLORS['muted'],
                text=f'{_SHOWN} envois les plus récents sur {len(shown)} · utilisez la recherche pour les autres')
            y += px(32, scale)
        canvas.configure(scrollregion=(0, 0, width, max(y, canvas.winfo_height())),
                         yscrollincrement=px(8, scale))
        canvas.yview_moveto(position)
        for index, row in enumerate(self._rows):
            if row[0].path == selected:
                self._highlight(index)

    def _draw_day(self, day, today, top, uploads):
        """En-tête de jour cliquable : flèche, date et, replié, le nombre d'envois."""
        canvas, scale = self._canvas, self._scale
        folded, middle, x = self._is_folded(day, today), top + px(17, scale), px(16, scale)
        side = px(4, scale)
        points = ((x - side // 2, middle - side, x + side, middle, x - side // 2, middle + side) if folded else
                  (x - side, middle - side // 2, x + side, middle - side // 2, x, middle + side))
        canvas.create_polygon(*points, fill=UI_COLORS['muted'], outline='')
        font = self._font(12, 'bold')
        label = _day_label(day, today)
        if folded:
            label += f'  ·  {len(uploads)} envoi{"s" if len(uploads) > 1 else ""}'
        left = px(28, scale)
        canvas.create_text(left, middle, text=label, anchor='w', font=font, fill=UI_COLORS['muted'])
        new = sum(map(self._is_new, uploads))
        if folded and new:
            canvas.create_text(left + font.measure(label) + px(10, scale), middle, anchor='w', font=font,
                               fill=UI_COLORS['accent'], text=f'● {new} nouvelle{"s" if new > 1 else ""}')
        self._days.append((day, top, top + px(_DAY, scale)))

    def _is_folded(self, day, today):
        """Jours passés repliés par défaut ; un clic inverse l'état du jour."""
        return (day < today) != (day in self._folded)

    def _day_at(self, event):
        y = self._canvas.canvasy(event.y)
        return next((day for day, top, bottom in self._days if top <= y < bottom), None)

    def _toggle_day(self, day):
        self._folded ^= {day}
        self._draw()

    def _canvas_scale(self):
        scale = self.frame._get_widget_scaling()
        if scale != getattr(self, '_scale', None):
            self._scale = scale
            self._images.clear()
        return scale

    def _draw_empty(self, width):
        if self.uploads:
            title, detail = 'Aucun envoi ne correspond', 'Modifiez la recherche ou affichez toutes les traces.'
        elif self.checked_at is None:
            title, detail = ('Serveur non consulté', 'Utilisez Actualiser pour réessayer.') if self.message else (
                'Lecture du serveur…', '')
        else:
            title, detail = 'Aucune trace reçue', 'Les envois faits depuis MekaGyver apparaîtront ici.'
        middle = self._canvas.winfo_height() // 2
        self._canvas.create_text(width // 2, middle - px(10, self._scale), text=title,
                                 font=self._font(14, 'bold'), fill=UI_COLORS['text'])
        self._canvas.create_text(width // 2, middle + px(12, self._scale), text=detail,
                                 font=self._font(12), fill=UI_COLORS['muted'])
        self._canvas.configure(scrollregion=(0, 0, width, self._canvas.winfo_height()))

    def _draw_row(self, index):
        canvas, scale, x = self._canvas, self._scale, self._x
        upload, top, bottom = self._rows[index]
        tag, current, new = f'row{index}', index == self._current, self._is_new(upload)
        canvas.delete(tag)
        background = UI_COLORS['surface'] if current else UI_COLORS['panel']
        right = x['delete'] + px(_DELETE, scale)
        canvas.create_rectangle(px(8, scale), top, right + px(6, scale), bottom, fill=background, width=0, tags=tag)
        canvas.create_line(px(14, scale), bottom - 1, right, bottom - 1, fill='#1c2b3c', tags=tag)
        middle = (top + bottom) // 2
        if new:
            canvas.create_text(x['dot'], middle, text='●', font=self._font(11), fill=UI_COLORS['accent'], tags=tag)
        room = x['time'] - x['name'] - px(16, scale)
        title, detail = self._font(13, 'bold' if new else 'normal'), self._font(11)
        canvas.create_text(x['name'], middle - px(9, scale), anchor='w', font=title, fill=UI_COLORS['text'],
                           text=self._fit(upload.pharmacy, title, room), tags=tag)
        canvas.create_text(x['name'], middle + px(10, scale), anchor='w', font=detail, fill=UI_COLORS['muted'],
                           text=self._fit(_describe(upload.name), detail, room), tags=tag)
        canvas.create_text(x['time'], middle, anchor='w', font=self._font(12), fill=UI_COLORS['text'],
                           text=f'{upload.moment:%H:%M}', tags=tag)
        canvas.create_text(x['size'], middle, anchor='e', font=self._font(12), fill=UI_COLORS['muted'],
                           text=_size(upload.size), tags=tag)
        active = upload.path == self.active
        state, color = (('Réception…', UI_COLORS['accent']) if active else
                        ('Nouvelle', UI_COLORS['accent']) if new else ('Récupérée', UI_COLORS['dim']))
        canvas.create_text(x['state'], middle, anchor='w', font=self._font(12), fill=color, text=state, tags=tag)
        if self.busy:
            fill, ink = UI_COLORS['surface'], UI_COLORS['dim']
        elif new:
            fill, ink = UI_COLORS['accent_hover' if current else 'accent'], UI_COLORS['accent_text']
        else:
            fill, ink = UI_COLORS['hover' if current else 'control'], UI_COLORS['text']
        height = px(28, scale)
        self._box(x['action'], middle - height // 2, px(84, scale), height, fill, background, tag)
        canvas.create_text(x['action'] + px(42, scale), middle, text='Ouvrir', fill=ink,
                           font=self._font(12, 'bold' if new else 'normal'), tags=tag)
        # Corbeille : suppression de cet envoi sur le serveur, après confirmation.
        side = px(_DELETE, scale)
        trash = UI_COLORS['dim'] if self.busy else ('#ff8080' if current else UI_COLORS['muted'])
        self._box(x['delete'], middle - height // 2, side, height,
                  UI_COLORS['surface'] if current else background, background, tag)
        canvas.create_text(x['delete'] + side // 2, middle, text='🗑', fill=trash,
                           font=self._font(12), tags=tag)

    # ----- Souris et clavier -----

    def _scrolled(self, first, last):
        self._scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self._scrollbar.grid_remove()
        else:
            self._scrollbar.grid(row=1, column=1, sticky='ns')

    def _wheel(self, event):
        self._canvas.yview_scroll(round(-event.delta / 120 * 6), 'units')
        self._hover(event)

    def _row_at(self, event):
        y = self._canvas.canvasy(event.y)
        return next((index for index, (_, top, bottom) in enumerate(self._rows) if top <= y < bottom), None)

    def _on_button(self, event, index):
        return index is not None and not self.busy and 0 <= event.x - self._x['action'] <= px(84, self._scale)

    def _on_delete(self, event, index):
        return index is not None and not self.busy and 0 <= event.x - self._x['delete'] <= px(_DELETE, self._scale)

    def _hover(self, event):
        index = self._row_at(event)
        self._highlight(index)
        pointer = (self._on_button(event, index) or self._on_delete(event, index)
                   or self._day_at(event) is not None)
        self._canvas.configure(cursor='hand2' if pointer else '')

    def _highlight(self, index):
        previous, self._current = self._current, index
        if previous != index:
            for item in (previous, index):
                if item is not None:
                    self._draw_row(item)

    def _click(self, event):
        self._canvas.focus_set()
        day = self._day_at(event)
        if day is not None:
            self._toggle_day(day)
            return
        index = self._row_at(event)
        if self._on_delete(event, index):
            self._delete_one(self._rows[index][0])
        elif self._on_button(event, index):
            self._open(index)

    def _move(self, step):
        if not self._rows:
            return 'break'
        index = 0 if self._current is None else min(max(self._current + step, 0), len(self._rows) - 1)
        self._highlight(index)
        _, top, bottom = self._rows[index]
        height = self._canvas.winfo_height()
        total = float(self._canvas.cget('scrollregion').split()[3])
        if top < self._canvas.canvasy(0):
            self._canvas.yview_moveto(top / total)
        elif bottom > self._canvas.canvasy(height):
            self._canvas.yview_moveto((bottom - height + px(8, self._scale)) / total)
        return 'break'

    # ----- Suppression sur le serveur -----

    def _delete_one(self, upload):
        if messagebox.askyesno('Supprimer la trace',
                f'Supprimer définitivement du serveur la trace de {upload.pharmacy}'
                f' reçue le {upload.moment:%d/%m/%Y à %H:%M} ?', icon='warning', parent=self.frame):
            self._delete([upload])

    def _delete_all(self):
        uploads = list(self.uploads)
        if not uploads or self.busy or self.refreshing:
            return
        count = len(uploads)
        if messagebox.askyesno('Supprimer toutes les traces',
                f'Supprimer définitivement du serveur les {count} trace{"s" if count > 1 else ""} reçue'
                f'{"s" if count > 1 else ""} ?', icon='warning', parent=self.frame):
            self._delete(uploads)

    def _delete(self, uploads):
        """DELE dans un worker ; la liste est mise à jour par la file UI."""
        password = self.password
        self.busy = True
        self.message = ''
        self._render()

        def run():
            error = ''
            try:
                trace_inbox.purge(uploads, password, self.cancel)
            except ImportCancelled:
                return
            except Exception as exc:
                error = f'Suppression impossible : {exc}'
            finally:
                self.inbox.forget(uploads)
            self.view.post_ui(self._deleted, {upload.path for upload in uploads}, error)
        threading.Thread(target=run, name='Suppression SAV', daemon=True).start()

    def _deleted(self, paths, error):
        self.busy = False
        if self.cancel.is_set():
            return
        if error:
            self.message = error
            self.refresh()
        else:
            self.uploads = [upload for upload in self.uploads if upload.path not in paths]
            count = len(paths)
            self.message = ''
            self._status_note = f'{count} trace{"s" if count > 1 else ""} supprimée{"s" if count > 1 else ""}'
        self._render()

    def _open(self, index):
        if index is None or self.busy:
            return
        upload = self._rows[index][0]
        self.active = upload.path
        if not self.on_fetch(upload):
            self.active = None

    def fetch(self, upload, cancel, on_progress, on_finished):
        """Télécharge hors du thread UI ; `on_finished(path, error)` revient par la file UI."""
        def run():
            path, error = None, None
            try:
                path = trace_inbox.fetch(upload, self.password, desktop_reports_dir().parent / 'trace alpha',
                    cancel, lambda message: self.view.post_ui(on_progress, cancel, message))
                trace_inbox.remember(upload.path)
            except ImportCancelled:
                pass
            except Exception as exc:
                error = f'Impossible de récupérer la trace : {exc}'
            self.view.post_ui(on_finished, cancel, path, error)
        threading.Thread(target=run, name='Récupération SAV', daemon=True).start()
