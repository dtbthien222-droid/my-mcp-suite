"""Unit tests verifying O(1) UniqueID lookup, ScreenUpdating suspension, and mpxj fast path."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import msp_core
import msp_fast


class _FakeTask:
    def __init__(self, uid, tid, name):
        self.UniqueID = uid
        self.ID = tid
        self.Name = name


class _TasksWithLookup(list):
    def UniqueID(self, uid):
        for t in self:
            if t.UniqueID == uid:
                return t
        raise ValueError("not found")


class _FakeApp:
    def __init__(self):
        self.Calculation = -1
        self.ScreenUpdating = True


def test_find_task_uses_o1_lookup_when_available():
    t1 = _FakeTask(101, 1, "Alpha")
    t2 = _FakeTask(202, 2, "Beta")

    class Proj:
        Tasks = _TasksWithLookup([t1, t2])

    assert msp_core._find_task(Proj, 202) is t2
    assert msp_core._find_task(Proj, 999) is None


def test_find_task_falls_back_to_linear_for_plain_list():
    t1 = _FakeTask(101, 1, "Alpha")

    class Proj:
        Tasks = [None, t1]

    assert msp_core._find_task(Proj, 101) is t1
    assert msp_core._find_task(Proj, 999) is None


def test_calculo_suspenso_suspends_and_restores_calc_and_screen():
    app = _FakeApp()
    with msp_core.calculo_suspenso(app):
        assert app.Calculation == 0
        assert app.ScreenUpdating is False
    assert app.Calculation == -1
    assert app.ScreenUpdating is True


def test_mpxj_fast_path_is_available():
    ok = msp_fast.disponivel()
    assert ok is True, f"Expected mpxj fast path ready, got: {msp_fast.motivo_indisponivel()}"
