"""用模拟操作器和绘制的卡框验证货币战争开箱，不连接游戏。"""

from unittest.mock import Mock, call

import pytest

from SRACore.operators.model import Box
from tasks.currency_wars.CurrencyWars import CurrencyWars
from tasks.img import CWIMG, IMG
from tests.image_processing_cases import equipment_frame


@pytest.fixture
def game():
    task = CurrencyWars.__new__(CurrencyWars)
    op = task.operator = Mock()
    op.screenshot.return_value = equipment_frame()
    op.locate.return_value = None
    op.locate_any.return_value = (0, Box(1, 1, 1, 1))
    return task


def prompt(count=1):
    return [([], "选择装备", 1), ([], f"请选择{count}个", 1)]


def test_delayed_box_selects_inside_right_card(game):
    op = game.operator
    op.locate.side_effect = [Box(100, 200, 20, 20), None, None, None, None]
    op.ocr.side_effect = [None, prompt(), prompt(), None, None]
    game._open_rewards()
    assert op.mouse_down.call_args_list == [call(110, 210), call(pytest.approx(1389 / 1920),
                                                              pytest.approx(203.5 / 1080))]
    assert op.sleep.call_args_list.count(call(0.15)) == op.mouse_up.call_count == 2


def test_two_items_then_confirm_once(game):
    op = game.operator
    op.ocr.side_effect = [prompt(2)] * 5 + [None, None]
    op.locate.side_effect = lambda img, **kw: Box(700, 700, 10, 10) if img == IMG.ENSURE2 else None
    assert game.handle_equipment_choice(None) is False
    assert [c.args[0] for c in op.mouse_down.call_args_list] == pytest.approx([1389 / 1920, 1099 / 1920, 705])


def test_early_close_prevents_second_click(game):
    op = game.operator
    op.ocr.side_effect = [prompt(2), prompt(2), None, None, None]
    game._choose_reward()
    assert op.mouse_down.call_count == 1


def test_no_popup_never_clicks_board(game):
    op = game.operator
    op.ocr.return_value = None
    op.locate.side_effect = lambda img, **kw: Box(10, 10, 10, 10) if img == CWIMG.OPEN else None
    with pytest.raises(RuntimeError, match="未稳定"):
        game._open_rewards()
    op.mouse_down.assert_called_once_with(15, 15)


def test_stuck_popup_never_reopens_or_deselects(game):
    op = game.operator
    op.ocr.return_value = prompt()
    with pytest.raises(RuntimeError, match="未返回"):
        game._choose_reward()
    assert op.mouse_down.call_count == 1


def test_release_on_interruption(game):
    game.operator.sleep.side_effect = InterruptedError
    with pytest.raises(InterruptedError):
        game._press_reward(10, 10)
    game.operator.mouse_up.assert_called_once_with()

def test_moved_cards_prevent_stale_click(game):
    op = game.operator
    op.ocr.return_value = prompt(2)
    op.screenshot.side_effect = [equipment_frame(), equipment_frame(), equipment_frame(fault="empty")]
    with pytest.raises(RuntimeError, match="位置发生变化"):
        game._choose_reward()
    assert op.mouse_down.call_count == 1


def test_missing_card_borders_never_clicks_equipment(game):
    op = game.operator
    op.ocr.return_value = prompt()
    op.screenshot.return_value = equipment_frame(fault="sides_missing")
    with pytest.raises(RuntimeError, match="未稳定"):
        game._choose_reward()
    op.mouse_down.assert_not_called()
