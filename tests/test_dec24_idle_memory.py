"""24 Dec 2026: old swap alone does not keep the app's idle work from ever running."""
import pytest

from canongraph import sysmem as M

G = 1 << 30


@pytest.mark.parametrize("kernel,free,held", [(1, 14 * G, False), (1, 3 * G, True), (1, None, True), (2, 14 * G, True), (4, 14 * G, True), (None, 14 * G, True)])
def test_swap_past_half_the_memory_with_plenty_free(kernel, free, held):
    s = {"physical": 36 * G, "swap_used": 22 * G, "swap_total": 23 * G, "kernel_level": kernel, "available": free}
    assert M.pressure(s) == "critical" and M.pressed_for_idle_work(s) is held
