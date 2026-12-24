import tkinter as tk
import unittest
from unittest.mock import Mock

from desktop import rejoiner_gui as app


class SelectionTests(unittest.TestCase):
    SHIFT, CTRL = 0x0001, 0x0004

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
        for row in ("a", "b", "c"):
            ui.tree.insert("", "end", iid=row)
            ui.dot_tree.insert("", "end", iid=row)
        ui.deiconify()
        ui.update()
        self.time = 1000

    def click(self, target, x=5, y=5, state=0):
        self.time += 1000
        for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
            target.event_generate(event, x=x, y=y, time=self.time, state=state)
            self.ui.update()

    def test_blank_space_below_rows_and_elsewhere(self):
        ui = self.ui
        for widget in (ui.tree, ui.dot_tree, ui.list_fill, ui.foot, ui.bar, ui):
            with self.subTest(widget=widget):
                ui.select_all()
                ui.update()
                _, y, _, h = ui.tree.bbox("c")
                self.click(widget, 5, y + h if widget in (ui.tree, ui.dot_tree) else 5)
                self.assertEqual(ui.tree.selection(), ())
                self.assertEqual(ui.dot_tree.selection(), ())
                self.assertEqual(ui.kill_btn.cget("text"), "Kill Instance")

    def test_rows_and_buttons(self):
        ui = self.ui
        self.click(ui.tree, 10, ui.tree.bbox("a")[1] + 5)
        self.click(ui.dot_tree, 10, ui.dot_tree.bbox("b")[1] + 5, self.CTRL)
        self.assertEqual(ui.tree.selection(), ("a", "b"))
        self.click(ui.kill_btn)
        self.assertEqual(self.used, [("a", "b")])
        self.assertEqual(ui.tree.selection(), ())
        self.click(ui.select_all_btn)
        self.assertEqual(ui.tree.selection(), ("a", "b", "c"))
        self.click(ui.select_all_btn)
        self.assertEqual(ui.tree.selection(), ())

    def test_click_ctrl_and_shift(self):
        ui = self.ui
        for tree in (ui.tree, ui.dot_tree):
            with self.subTest(tree=tree):
                ui.clear_account_selection()
                for row, state, expected in (
                        ("a", 0, "a"), ("b", 0, "b"), ("b", 0, "b"),
                        ("a", self.CTRL, "ab"), ("b", self.CTRL, "a"), ("b", self.CTRL, "ab"),
                        ("c", 0, "c"), ("a", self.SHIFT, "abc"), ("b", self.SHIFT, "bc"),
                        ("a", 0, "a")):
                    self.click(tree, 10, tree.bbox(row)[1] + 5, state)
                    self.assertEqual(ui.tree.selection(), tuple(expected))
                    self.assertEqual(ui.dot_tree.selection(), tuple(expected))

    def test_dragging_keeps_the_selection(self):
        ui = self.ui
        ui.save_order = Mock()
        ui.sync_dots = Mock()
        ui.tree.selection_set(("a", "b"))
        start, end = ui.tree.bbox("a")[1] + 5, ui.tree.bbox("c")[1] + 5
        ui.tree.event_generate("<ButtonPress-1>", x=10, y=start)
        ui.tree.event_generate("<B1-Motion>", x=10, y=end)
        ui.tree.event_generate("<ButtonRelease-1>", x=10, y=end)
        ui.update()
        self.assertEqual(ui.tree.get_children()[0], "c")
        self.assertEqual(set(ui.tree.selection()), {"a", "b"})
        ui.save_order.assert_called_once()

    def test_double_click(self):
        ui = self.ui
        ui.edit = Mock()
        y = ui.tree.bbox("a")[1] + 5
        for state, calls in ((self.CTRL, 0), (0, 1)):
            self.time += 5000
            for step in range(2):
                for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                    ui.tree.event_generate(event, x=10, y=y, time=self.time + step * 50, state=state)
                    ui.update()
            self.assertEqual(ui.edit.call_count, calls)
            self.assertEqual(ui.tree.selection(), ("a",) if calls else ())
