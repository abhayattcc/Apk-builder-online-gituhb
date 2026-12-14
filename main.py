import os, threading, time
import cv2
from kivy.app import App
from kivy.clock import Clock
from kivy.graphics.texture import Texture
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserIconView
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.slider import Slider
from kivy.uix.spinner import Spinner
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.uix.textinput import TextInput
from kivy.utils import platform

from engine import (
    AudioClip, Character, OfflineAnimationEngine, PropItem,
    load_audio_mono, load_image_bgra, remove_bg, split_3x2_sheet,
)

class StagePreview(Image):
    def __init__(self, app_ref, **kw):
        super().__init__(**kw)
        self.app_ref = app_ref
        self.allow_stretch = True
        self.keep_ratio = True

    def on_touch_move(self, touch):
        if self.collide_point(*touch.pos):
            eng = self.app_ref.engine
            nx = (touch.x - self.x) / max(1.0, self.width)
            ny = 1.0 - (touch.y - self.y) / max(1.0, self.height)
            c = self.app_ref.current_char()
            if c:
                c.x = max(40, min(eng.width - 40, nx * eng.width))
                c.y = max(120, min(eng.height - 20, ny * eng.height))
            return True
        return super().on_touch_move(touch)

class ToonCraftApp(App):
    def build(self):
        self.title = "ToonCraft Python Offline"
        if platform == "android":
            from android.permissions import Permission, request_permissions
            request_permissions([
                Permission.READ_EXTERNAL_STORAGE,
                Permission.WRITE_EXTERNAL_STORAGE,
                "android.permission.READ_MEDIA_IMAGES",
                "android.permission.READ_MEDIA_AUDIO",
            ])

        self.engine = OfflineAnimationEngine(1280, 720)
        self.sel_char_idx = 0
        self.auto_cutout = True
        self.cutout_tol = 38
        self.playing = False
        self.cur_time = 0.0

        root = BoxLayout(orientation="vertical", padding=6, spacing=6)
        self.status_lbl = Label(text="Native Python Engine Ready (100% Offline)", size_hint_y=None, height=34)
        root.add_widget(self.status_lbl)

        self.preview = StagePreview(self, size_hint_y=0.45)
        root.add_widget(self.preview)

        # Playback + Timeline Bar
        play_bar = BoxLayout(size_hint_y=None, height=44, spacing=5)
        self.btn_play = Button(text="Play", on_press=self.toggle_play)
        play_bar.add_widget(self.btn_play)
        play_bar.add_widget(Button(text="+ Keyframe", on_press=lambda *_: self.add_kf()))
        play_bar.add_widget(Button(text="Export MP4", background_color=(0.95, 0.62, 0.04, 1), on_press=self.start_export))
        root.add_widget(play_bar)

        self.scrubber = Slider(min=0, max=self.engine.duration, value=0, size_hint_y=None, height=34)
        self.scrubber.bind(value=self.on_scrub)
        root.add_widget(self.scrubber)

        # Tabs
        tabs = TabbedPanel(do_default_tab=False, size_hint_y=0.42)

        # Tab 1: Character Upload & Auto-Cutout
        t_char = TabbedPanelItem(text="Characters")
        cbox = BoxLayout(orientation="vertical", spacing=5, padding=6)
        row1 = BoxLayout(size_hint_y=None, height=42, spacing=5)
        self.char_spin = Spinner(text="Aarav", values=[c.name for c in self.engine.characters])
        self.char_spin.bind(text=self.on_pick_char)
        row1.add_widget(self.char_spin)
        row1.add_widget(Button(text="+ New", size_hint_x=0.4, on_press=self.add_char))
        row1.add_widget(Button(text="Flip", size_hint_x=0.35, on_press=self.flip_char))
        cbox.add_widget(row1)

        row2 = BoxLayout(size_hint_y=None, height=42, spacing=5)
        row2.add_widget(Button(text="3x2 Sheet", on_press=lambda *_: self.open_picker("sheet")))
        row2.add_widget(Button(text="Head PNG", on_press=lambda *_: self.open_picker("head")))
        row2.add_widget(Button(text="Torso PNG", on_press=lambda *_: self.open_picker("torso")))
        row2.add_widget(Button(text="Full PNG", on_press=lambda *_: self.open_picker("full")))
        cbox.add_widget(row2)

        row3 = BoxLayout(size_hint_y=None, height=42, spacing=5)
        self.act_spin = Spinner(text="talk", values=["idle", "talk", "walk", "run", "wave", "sit", "sleep", "fight"])
        self.act_spin.bind(text=self.on_action)
        row3.add_widget(self.act_spin)
        self.speech_in = TextInput(hint_text="Speech bubble...", multiline=False)
        self.speech_in.bind(text=self.on_speech)
        row3.add_widget(self.speech_in)
        cbox.add_widget(row3)
        t_char.add_widget(cbox)
        tabs.add_widget(t_char)

        # Tab 2: Background & Props
        t_scene = TabbedPanelItem(text="BG & Props")
        sbox = BoxLayout(orientation="vertical", spacing=6, padding=6)
        srow = BoxLayout(size_hint_y=None, height=44, spacing=5)
        srow.add_widget(Button(text="Upload BG", on_press=lambda *_: self.open_picker("bg")))
        srow.add_widget(Button(text="Upload Prop (Cutout)", on_press=lambda *_: self.open_picker("prop")))
        sbox.add_widget(srow)
        bg_spin = Spinner(text="park", values=["park", "sunset", "night", "greenscreen"], size_hint_y=None, height=42)
        bg_spin.bind(text=lambda _, v: setattr(self.engine, "bg_type", v))
        sbox.add_widget(bg_spin)
        t_scene.add_widget(sbox)
        tabs.add_widget(t_scene)

        # Tab 3: Timed Audio
        t_aud = TabbedPanelItem(text="Timed Audio")
        abox = BoxLayout(orientation="vertical", spacing=6, padding=6)
        arow = BoxLayout(size_hint_y=None, height=42, spacing=5)
        self.audio_start_in = TextInput(text="0.0", hint_text="Start sec", multiline=False, size_hint_x=0.35)
        arow.add_widget(self.audio_start_in)
        arow.add_widget(Button(text="+ Upload Timed WAV/MP3", on_press=lambda *_: self.open_picker("audio")))
        abox.add_widget(arow)
        self.audio_list_lbl = Label(text="No timed audio clips yet.")
        abox.add_widget(self.audio_list_lbl)
        t_aud.add_widget(abox)
        tabs.add_widget(t_aud)

        root.add_widget(tabs)
        Clock.schedule_interval(self.update_preview, 1.0 / 24.0)
        return root

    def current_char(self):
        return self.engine.characters[self.sel_char_idx] if self.engine.characters else None

    def on_pick_char(self, _, name):
        for i, c in enumerate(self.engine.characters):
            if c.name == name:
                self.sel_char_idx = i
                self.act_spin.text = c.action
                self.speech_in.text = c.speech
                break

    def add_char(self, *_):
        n = len(self.engine.characters) + 1
        self.engine.characters.append(Character(f"char_{n}", f"Hero {n}", x=360 + n * 80, y=585))
        self.char_spin.values = [c.name for c in self.engine.characters]
        self.char_spin.text = f"Hero {n}"

    def flip_char(self, *_):
        c = self.current_char()
        if c: c.flip = -c.flip

    def on_action(self, _, act):
        c = self.current_char()
        if c: c.action = act

    def on_speech(self, _, txt):
        c = self.current_char()
        if c: c.speech = txt

    def add_kf(self):
        self.engine.add_keyframe(self.cur_time)
        self.status_lbl.text = f"Keyframe saved @ {self.cur_time:.1f}s"

    def toggle_play(self, *_):
        self.playing = not self.playing
        self.btn_play.text = "Pause" if self.playing else "Play"

    def on_scrub(self, _, val):
        if not self.playing:
            self.cur_time = float(val)

    def open_picker(self, target):
        start_dir = "/storage/emulated/0" if os.path.exists("/storage/emulated/0") else os.path.expanduser("~")
        box = BoxLayout(orientation="vertical", spacing=6)
        fc = FileChooserIconView(path=start_dir)
        box.add_widget(fc)
        btns = BoxLayout(size_hint_y=None, height=44, spacing=6)
        pop = Popup(title=f"Select file ({target})", content=box, size_hint=(0.95, 0.9))
        btns.add_widget(Button(text="Cancel", on_press=pop.dismiss))
        btns.add_widget(Button(text="Load", on_press=lambda *_: self._handle_picked(target, fc.selection, pop)))
        box.add_widget(btns)
        pop.open()

    def _handle_picked(self, target, selection, pop):
        pop.dismiss()
        if not selection:
            return
        path = selection[0]
        try:
            c = self.current_char()
            if target == "sheet" and c:
                c.head_img, c.torso_img = split_3x2_sheet(path, self.cutout_tol)
                c.full_img = None
            elif target == "head" and c:
                img = load_image_bgra(path)
                c.head_img = remove_bg(img, self.cutout_tol) if self.auto_cutout else img
            elif target == "torso" and c:
                img = load_image_bgra(path)
                c.torso_img = remove_bg(img, self.cutout_tol) if self.auto_cutout else img
            elif target == "full" and c:
                img = load_image_bgra(path)
                c.full_img = remove_bg(img, self.cutout_tol) if self.auto_cutout else img
            elif target == "bg":
                self.engine.custom_bg = load_image_bgra(path)
                self.engine.bg_type = "custom"
            elif target == "prop":
                img = load_image_bgra(path)
                clean = remove_bg(img, self.cutout_tol) if self.auto_cutout else img
                self.engine.props.append(PropItem(f"p_{len(self.engine.props)+1}", os.path.basename(path), img=clean))
            elif target == "audio":
                samples, dur = load_audio_mono(path)
                st = float(self.audio_start_in.text or "0.0")
                spk = c.char_id if c else "all"
                self.engine.audio_clips.append(AudioClip(f"a_{len(self.engine.audio_clips)+1}", os.path.basename(path), path, st, spk, 1.0, samples, dur))
                self.audio_list_lbl.text = "\n".join(f"{a.name} @ {a.start_time:.1f}s ({a.duration:.1f}s)" for a in self.engine.audio_clips)
            self.status_lbl.text = f"Loaded {target}: {os.path.basename(path)}"
        except Exception as exc:
            self.status_lbl.text = f"Error: {exc}"

    def start_export(self, *_):
        self.playing = False
        self.btn_play.text = "Play"
        out_dir = "/storage/emulated/0/Download/ToonCraftPython" if platform == "android" else os.path.expanduser("~/ToonCraftPython")
        out_mp4 = os.path.join(out_dir, f"ToonCraft_{int(time.time())}.mp4")
        self.status_lbl.text = "Exporting offline MP4..."

        def worker():
            try:
                saved = self.engine.export_mp4(
                    out_mp4, fps=24,
                    progress_cb=lambda p: Clock.schedule_once(lambda *_: setattr(self.status_lbl, "text", f"Exporting MP4: {int(p*100)}%")),
                )
                Clock.schedule_once(lambda *_: setattr(self.status_lbl, "text", f"Saved: {saved}"))
            except Exception as exc:
                Clock.schedule_once(lambda *_: setattr(self.status_lbl, "text", f"Export error: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def update_preview(self, dt):
        if self.playing:
            self.cur_time = (self.cur_time + dt) % self.engine.duration
            self.scrubber.value = self.cur_time
        frame = self.engine.render_frame_bgr(self.cur_time)
        rgb = cv2.cvtColor(cv2.flip(frame, 0), cv2.COLOR_BGR2RGB)
        if not self.preview.texture or self.preview.texture.size != (frame.shape[1], frame.shape[0]):
            self.preview.texture = Texture.create(size=(frame.shape[1], frame.shape[0]), colorfmt="rgb")
        self.preview.texture.blit_buffer(rgb.tobytes(), colorfmt="rgb", bufferfmt="ubyte")
        self.preview.canvas.ask_update()

if __name__ == "__main__":
    ToonCraftApp().run()