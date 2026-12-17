import pytest

from wingman.actions import ActionParseError, parse_action


def test_parses_click_on_element():
    a = parse_action('{"thought": "the send button", "action": "click", "element": 12}')
    assert (a.kind, a.element, a.thought) == ("click", 12, "the send button")


def test_parses_coordinates_and_fenced_json_with_chatter():
    a = parse_action('Sure!\n```json\n{"action": "double_click", "x": "100", "y": 200.5}\n```\nDone.')
    assert (a.kind, a.x, a.y) == ("double_click", 100.0, 200.5)


def test_ignores_think_blocks_and_braces_inside_strings():
    a = parse_action('<think>maybe {"action": "wait"}</think>{"action": "type", "text": "a {b} \\"c\\""}')
    assert a.kind == "type" and a.text == 'a {b} "c"'


@pytest.mark.parametrize("raw", [
    '{"thought": "t", "action": {"click": {"element": 4}}}',
    '{"thought": "t", "action": {"type": "click", "element": 4}}',
    '{"thought": "t", "click": {"element": 4}}',
])
def test_nested_shapes_from_small_models_are_flattened(raw):
    a = parse_action(raw)
    assert (a.kind, a.element, a.thought) == ("click", 4, "t")


def test_type_action_with_text_field_is_not_mistaken_for_nesting():
    a = parse_action('{"action": "type", "text": "hi"}')
    assert (a.kind, a.text) == ("type", "hi")


def test_key_is_normalised():
    assert parse_action('{"action": "key", "keys": " CMD+L "}').keys == "cmd+l"


def test_wait_is_clamped():
    assert parse_action('{"action": "wait", "seconds": 999}').seconds == 30.0


def test_done_defaults_to_success():
    a = parse_action('{"action": "done", "summary": "ok"}')
    assert a.success and a.summary == "ok"


@pytest.mark.parametrize(
    "raw, msg",
    [
        ("no json here", "no JSON"),
        ('{"action": "fly"}', "must be one of"),
        ('{"action": "click"}', "needs 'element'"),
        ('{"action": "click", "x": 5}', "must be a number"),
        ('{"action": "type", "text": ""}', "non-empty"),
        ('{"action": "scroll", "dy": 0}', "non-zero"),
        ('{"action": "key"}', "needs 'keys'"),
        ('{"action": "ask_user"}', "needs 'question'"),
        ('{"action": "click", "element": 1', "unterminated"),
    ],
)
def test_rejects_bad_actions_with_a_reason(raw, msg):
    with pytest.raises(ActionParseError, match=msg):
        parse_action(raw)


def test_describe_and_to_dict():
    a = parse_action('{"action": "type", "text": "hi", "element": 3, "risky": true}')
    assert a.describe() == "type 'hi' into element [3]"
    assert a.to_dict() == {"kind": "type", "element": 3, "text": "hi", "success": True, "risky": True}
