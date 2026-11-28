"""Tkinter window. Keyboard + mouse only (touchscreen is disabled on the reference machine).

Global keys (Super+Space, Super+1..4, Super+Escape) come from XFCE shortcuts through the
control socket. Inside the window: Space toggles, 1-5 switch modes, Esc cancels or hides,
Ctrl+Q quits, Enter confirms a pending command."""
import queue
import tkinter as tk

from .config import MODES
from .chat import ChatLog
from .ipc import CommandServer
from .lang import MODE_NAMES
from .map_canvas import TopographicMapCanvas
from .phrases import PHRASES

BG, FG, RED, DIM = "#111418", "#f2f2f2", "#c4161c", "#8a929c"
EN_COL, ES_COL = "#7fb8ff", "#ffb35c"     # Translate chat: English speaker blue (left), Spanish orange (right)
MODE_COLORS = {"translate": "#2d7dd2", "fieldtech": "#e0a100", "coding": "#3aa655", "maps": "#00a896", "emergency": RED}


class App:
    def __init__(self, cfg, build_controller, background=False):
        self.cfg = cfg
        self.background = background
        self.q = queue.Queue()
        self.root = tk.Tk()
        if background:
            self.root.withdraw()
        self.root.title("IRONCLAD Voice")
        self.root.configure(bg=BG)
        self.root.geometry("1100x720")
        if not background:
            try:
                self.root.attributes("-zoomed", True)   # start maximised on X11
            except tk.TclError:
                pass
        fs = int(cfg.get("font_size", 28))
        self.f_big = ("DejaVu Sans", fs, "bold")
        self.f_mid = ("DejaVu Sans", max(14, fs // 2))
        self.f_small = ("DejaVu Sans", 12)
        self.ctl, self.components = build_controller(cfg, lambda ev, p: self.q.put((ev, p)))
        self._build()
        self.server = CommandServer(lambda c, a: self._from_socket(c, a))
        self.server.bind()
        self.server.start()
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self._apply_mode(self.ctl.mode)
        self.root.after(100, self._poll)

    # ---------------------------------------------------------------- layout
    def _build(self):
        r = self.root
        top = tk.Frame(r, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.mode_lbl = tk.Label(top, text="", font=self.f_big, bg=BG, fg=FG, anchor="w")
        self.mode_lbl.pack(side="left")
        self.emerg_btn = tk.Button(top, text="EMERGENCY", font=("DejaVu Sans", 30, "bold"), bg=RED, fg="white",
                                   activebackground="#ff2a2a", activeforeground="white", relief="raised", bd=4,
                                   padx=30, pady=10, command=self.ctl.emergency, cursor="hand2")
        self.emerg_btn.pack(side="right")

        self.listen_bar = tk.Label(r, text="", font=self.f_mid, bg=BG, fg="white")
        self.listen_bar.pack(fill="x", padx=12)

        modes = tk.Frame(r, bg=BG)
        modes.pack(fill="x", padx=12, pady=4)
        self.mode_btns = {}
        for i, m in enumerate(["translate", "fieldtech", "coding", "maps"], 1):
            key_num = "5" if m == "maps" else str(i)
            b = tk.Button(modes, text=f"{key_num}  {MODE_NAMES[m]['en']}", font=self.f_small,
                          command=lambda m=m: self.ctl.set_mode(m))
            b.pack(side="left", padx=(0, 6))
            self.mode_btns[m] = b
        self.legend_lbl = tk.Label(
            modes,
            text="Ctrl+T: type · Space: listen (Translate: start/end conversation) · 1-5: modes · "
                 "Esc: stop speech / cancel / hide · Enter: send",
            font=("DejaVu Sans", 10), bg=BG, fg=DIM, anchor="center", justify="center",
        )
        self.legend_lbl.pack(side="left", fill="x", expand=True, padx=(12, 12))

        self.status = tk.Label(r, text="", font=self.f_small, bg=BG, fg=DIM, anchor="w")
        self.status.pack(fill="x", padx=12)
        self.transcript = tk.Label(r, text="", font=self.f_mid, bg=BG, fg="#9cc9ff", anchor="w",
                                   justify="left", wraplength=1050)
        self.transcript.pack(fill="x", padx=12, pady=(6, 2))
        self.answer = tk.Text(r, font=self.f_big, bg="#1b1f24", fg=FG, wrap="word", height=8,
                              relief="flat", bd=0, highlightthickness=0, padx=12, pady=10)
        self.answer.pack(fill="both", expand=True, padx=12, pady=6)
        self.answer.configure(state="disabled")
        # Translate mode: chat-style conversation instead of the single answer box.
        self.chat_log = ChatLog()
        self._last_turn_text = ""
        self.chat = tk.Text(r, bg="#1b1f24", fg=FG, wrap="word", height=8, relief="flat", bd=0,
                            highlightthickness=0, padx=12, pady=10)
        fs = int(self.cfg.get("font_size", 28))
        heard_font = ("DejaVu Sans", max(12, fs // 2))
        for lang, col, side in (("en", EN_COL, "left"), ("es", ES_COL, "right")):
            self.chat.tag_configure(f"heard_{lang}", font=heard_font, foreground=DIM, justify=side)
            self.chat.tag_configure(f"tr_{lang}", font=self.f_big, foreground=col, justify=side)
            self.chat.tag_configure(f"unc_{lang}", font=self.f_big, foreground="#9a9a9a", justify=side,
                                    overstrike=False)
        self.chat.tag_configure("gap", font=("DejaVu Sans", 6))
        self.chat.tag_configure("divider", font=("DejaVu Sans", 12), foreground=DIM, justify="center")
        self.chat.configure(state="disabled")
        self.map_frame = TopographicMapCanvas(r, self.cfg)
        self.extra = tk.Label(r, text="", font=self.f_small, bg=BG, fg=DIM, anchor="w", justify="left",
                              wraplength=1050)
        self.extra.pack(fill="x", padx=12)

        # Typed input: for when you don't want to talk. Ctrl+T (or click the box) to type,
        # Enter to send, Esc to cancel and go back to the voice keys.
        bar = tk.Frame(r, bg=BG)
        # Pack the bar ahead of the answer panel so it keeps its full height when the window is short.
        bar.pack(side="bottom", fill="x", padx=12, pady=(4, 10), before=self.answer)
        self.type_lbl = tk.Label(bar, text="TYPE / ESCRIBA  ▸", font=self.f_small, bg=BG, fg=DIM)
        self.type_lbl.pack(side="left", padx=(0, 8))
        self.entry = tk.Entry(bar, font=("DejaVu Sans", 26), bg="#1b1f24", fg=FG, insertbackground=FG,
                              relief="flat", highlightthickness=3, highlightbackground=DIM,
                              highlightcolor=FG)
        self.entry.pack(side="left", fill="x", expand=True, ipady=16)
        self.send_btn = tk.Button(bar, text="Send / Enviar", font=("DejaVu Sans", 18, "bold"), padx=18, pady=14,
                                  command=self._submit_typed, cursor="hand2")
        self.send_btn.pack(side="left", padx=(8, 0))
        self.entry.bind("<Return>", self._submit_typed)
        self.entry.bind("<KP_Enter>", self._submit_typed)
        self.entry.bind("<Escape>", self._leave_typing)
        self.entry.bind("<FocusIn>", lambda e: self.type_lbl.configure(fg=FG))
        self.entry.bind("<FocusOut>", lambda e: self.type_lbl.configure(fg=DIM))

        # Emergency set phrases: click to speak in Spanish (EN shown under it)
        self.phrase_frame = tk.Frame(r, bg=BG)
        for c in range(4):
            self.phrase_frame.grid_columnconfigure(c, weight=1, uniform="ph")
        for i, ph in enumerate(PHRASES):
            b = tk.Button(self.phrase_frame, text=f"{ph['es']}\n{ph['en']}", font=self.f_small,
                          wraplength=250, justify="center", command=lambda ph=ph: self._say_phrase(ph))
            b.grid(row=i // 4, column=i % 4, padx=3, pady=3, sticky="ew")

        # While the typing box has focus, space and 1-5 are text, not controls.
        def voice_key(fn):
            return lambda e: None if self._typing() else fn(e)

        for seq, fn in [("<space>", voice_key(lambda e: None if self.ctl.mode == "maps" else self.ctl.toggle())),
                        ("<Escape>", lambda e: self._on_escape()),
                        ("<Return>", lambda e: self.ctl.confirm(by_key=True)),
                        ("<KP_Enter>", lambda e: self.ctl.confirm(by_key=True)),
                        ("<Control-t>", lambda e: self._focus_typing()),
                        ("<Control-q>", lambda e: self.quit())]:
            r.bind(seq, fn)
        for key_num, m in [("1", "translate"), ("2", "fieldtech"), ("3", "coding"), ("4", "emergency"), ("5", "maps")]:
            r.bind(key_num, voice_key(lambda e, m=m: self.ctl.emergency() if m == "emergency" else self.ctl.set_mode(m)))

    def _typing(self):
        try:
            return self.root.focus_get() is self.entry
        except KeyError:
            return False

    def _focus_typing(self):
        self.entry.focus_set()
        return "break"

    def _leave_typing(self, e=None):
        self.root.focus_set()
        self.ctl.cancel()
        return "break"

    def _on_escape(self, e=None):
        if self.ctl.state != "idle" or self.ctl.pending is not None:
            self.ctl.cancel()
        else:
            self.hide()

    def hide(self):
        self.ctl.cancel(quiet=True)
        self.root.withdraw()

    def _submit_typed(self, e=None):
        text = self.entry.get().strip()
        if not text:
            if self.ctl.pending:
                self.ctl.confirm(by_key=True)  # empty box + Enter runs a pending command
            else:
                self.ctl.type_hint()           # nothing pending: say how to type
            return "break"
        self.entry.delete(0, "end")
        self.ctl.submit_text(text)
        return "break"

    def _say_phrase(self, ph):
        self._set_answer(ph["es"])
        self.extra.configure(text=ph["en"])
        self.ctl._spawn(self.ctl.tts.say, ph["es"], "es")

    # ---------------------------------------------------------------- events
    def _from_socket(self, cmd, arg):
        if cmd in ("ping", "status"):
            return self.ctl.command(cmd, arg)
        self.q.put(("cmd", (cmd, arg)))   # run on the Tk thread
        return "ok"

    def _poll(self):
        try:
            while True:
                ev, p = self.q.get_nowait()
                self._handle(ev, p)
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _handle(self, ev, p):
        if ev == "cmd":
            self.ctl.command(*p)
        elif ev == "state":
            listening = p == "listening"
            in_session = getattr(self.ctl, "session", None) is not None
            text = ("●  LISTENING / ESCUCHANDO  ●" if listening else
                    "...working / traduciendo" if p == "working" and in_session else
                    "...working" if p == "working" else
                    "◀ SPEAKING / HABLANDO ▶   Esc = stop" if p == "speaking" and in_session else "")
            self.listen_bar.configure(text=text, bg=RED if listening else ("#2d7dd2" if text.startswith("◀") else BG))
        elif ev == "mode":
            self._apply_mode(p)
        elif ev == "status":
            self.status.configure(text=p or "")
        elif ev == "transcript":
            text, lang = p
            self.transcript.configure(text=f"[{lang.upper()}] {text}")
            self.extra.configure(text="")
        elif ev == "answer":
            self._set_answer(p)
            # Translate shows the chat; other replies (errors, "didn't catch that") go on the status line.
            last = self._last_turn_text
            if self.ctl.mode == "translate" and p and last is not None and p not in (last, "? " + last):
                self.status.configure(text=p)
        elif ev == "turn":
            self._add_chat(self.chat_log.add_turn(p))
            self._last_turn_text = p.get("translation") or ""
        elif ev == "session":
            self._add_chat(self.chat_log.add_divider(
                "Conversation started / Conversación iniciada" if p == "start" else
                "Conversation ended / Conversación terminada"))
        elif ev in ("extra", "command"):
            if ev == "extra":
                self.extra.configure(text=p)
        elif ev == "sources":
            pass
        elif ev == "error":
            self.status.configure(text="error: " + str(p))
        elif ev == "show":
            self.root.deiconify()
            self.root.update_idletasks()
            self._ensure_zoomed()
            self.root.after(30, self._ensure_zoomed)
            self.root.lift()
            self.root.focus_force()
        elif ev == "hide":
            self.hide()
        elif ev == "quit":
            self.quit()

    def _ensure_zoomed(self):
        try:
            self.root.attributes("-zoomed", True)
        except tk.TclError:
            pass

    def _add_chat(self, segs):
        self.chat.configure(state="normal")
        for text, tag in segs:
            self.chat.insert("end", text, tag)
        # keep the widget in step with the log (old turns drop off the top)
        lines = int(self.chat.index("end-1c").split(".")[0])
        if lines > 600:
            self.chat.delete("1.0", f"{lines - 600}.0")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _set_answer(self, text):
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.insert("1.0", text or "")
        self.answer.configure(state="disabled")

    def _apply_mode(self, mode):
        self.mode_lbl.configure(text=f"{MODE_NAMES[mode]['en']} / {MODE_NAMES[mode]['es']}",
                                fg=MODE_COLORS.get(mode, FG))
        for m, b in self.mode_btns.items():
            b.configure(relief="sunken" if m == mode else "raised")
        if mode == "maps":
            self.answer.pack_forget()
            self.chat.pack_forget()
            self.phrase_frame.pack_forget()
            self.map_frame.pack(fill="both", expand=True, padx=12, pady=6, before=self.extra)
            self.map_frame.redraw()
        else:
            self.map_frame.pack_forget()
            if mode == "translate":
                self.answer.pack_forget()
                self.chat.pack(fill="both", expand=True, padx=12, pady=6, before=self.extra)
                self.chat.see("end")
            else:
                self.chat.pack_forget()
                self.answer.pack(fill="both", expand=True, padx=12, pady=6, before=self.extra)
            if mode == "emergency":
                self.phrase_frame.pack(fill="x", padx=12, pady=(4, 10))
            else:
                self.phrase_frame.pack_forget()

    def quit(self):
        try:
            self.ctl.cancel(quiet=True)
            self.server.close()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()
