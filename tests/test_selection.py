import tkinter as tk
import unittest
from unittest.mock import Mock

from desktop import rejoiner_gui as app


class SelectionTests(unittest.TestCase):
    def setUp(self):
        # Exercise the real bindings without starting account monitoring or networking.
        ui = self.ui = app.App.__new__(app.App)
        tk.Tk.__init__(ui)
        self.addCleanup(ui.destroy)
        ui.withdraw()
        ui.attributes("-alpha", 0)
        ui.geometry("1180x720+0+0")
        app.apply_theme(ui)
        ui.cfg = {"settings": app.DEFAULT_SETTINGS, "hide_usernames": False}
        ui.box_off = ui.box_on = tk.PhotoImage(master=ui, width=1, height=1)
        ui.kill_selected = Mock(side_effect=lambda: self.used.append(ui.tree.selection()))
        self.used = []
        ui.build_ui()
        for row in ("a", "b"):
            ui.tree.insert("", "end", iid=row)
            ui.dot_tree.insert("", "end", iid=row)
        ui.deiconify()
        ui.update()
        self.time = 1000

    def click(self, target, x=5, y=5):
        self.time += 1000
        for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
            target.event_generate(event, x=x, y=y, time=self.time)
            self.ui.update()

    def test_blank_space_below_rows_and_elsewhere(self):
        ui = self.ui
        for widget in (ui.tree, ui.dot_tree, ui.list_fill, ui.foot, ui.bar, ui):
            with self.subTest(widget=widget):
                ui.select_all()
                ui.update()
                _, y, _, h = ui.tree.bbox("b")
                self.click(widget, 5, y + h if widget in (ui.tree, ui.dot_tree) else 5)
                self.assertEqual(ui.tree.selection(), ())
                self.assertEqual(ui.dot_tree.selection(), ())
                self.assertEqual(ui.kill_btn.cget("text"), "Kill Instance")

    def test_rows_and_buttons(self):
        ui = self.ui
        self.click(ui.tree, 10, ui.tree.bbox("a")[1] + 5)
        self.click(ui.dot_tree, 10, ui.dot_tree.bbox("b")[1] + 5)
        self.assertEqual(ui.tree.selection(), ("a", "b"))
        self.click(ui.kill_btn)
        self.assertEqual(self.used, [("a", "b")])
        self.assertEqual(ui.tree.selection(), ())
        self.click(ui.select_all_btn)
        self.assertEqual(ui.tree.selection(), ("a", "b"))
        self.click(ui.select_all_btn)
        self.assertEqual(ui.tree.selection(), ())
