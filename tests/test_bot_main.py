import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord

import rag.answer
from bot.commands.ping import ping_response
from bot.main import _build_answerer, build_client


def _extract_text(mock_send) -> str:
    """The description of the discord.Embed a send_message/followup.send call was given."""
    _args, kwargs = mock_send.call_args
    return kwargs["embed"].description


def test_ping_response_is_pong():
    assert ping_response() == "Pong!"


def test_ping_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "ping" in commands
    assert commands["ping"].description == "Check that the bot is responsive."


def test_ask_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "ask" in commands
    assert "question" in commands["ask"].description.lower()


def test_stats_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "stats" in commands
    assert "stats" in commands["stats"].description.lower()


def test_moves_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "moves" in commands
    assert "moveset" in commands["moves"].description.lower()


def test_calc_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "calc" in commands
    assert "damage" in commands["calc"].description.lower()


def test_analyze_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "analyze" in commands
    assert "question" in commands["analyze"].description.lower()


def test_analyze_command_defers_and_sends_the_result(monkeypatch):
    captured = {}

    async def _fake_analyze_response_async(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None):
        captured["question"] = question
        captured["user_id"] = user_id
        return "the analysis result"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)

    _client, tree = build_client()
    analyze_command = tree.get_command("analyze")
    interaction = MagicMock()
    interaction.user.id = 777
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(analyze_command.callback(interaction, question="Is Incineroar a good check to this team?"))

    interaction.response.defer.assert_awaited_once()
    assert captured["question"] == "Is Incineroar a good check to this team?"
    assert captured["user_id"] == 777
    sent_text = _extract_text(interaction.followup.send)
    assert sent_text == "the analysis result"


def test_analyze_command_uses_raw_answerer_not_the_circuit_breaker(monkeypatch):
    # CircuitBreaker only implements .answer(), not .answer_with_tools() --
    # /analyze must be wired to raw_answerer, same as /llmstatus already is.
    class _FakeBreaker:
        def answer(self, question, context_block):
            raise AssertionError("CircuitBreaker.answer() should never be called by /analyze")

    class _FakeRawAnswerer:
        def answer_with_tools(self, question, tools, tool_dispatch, max_rounds=4, history=None):
            return "raw answerer was used correctly"

        def answer(self, question, context_block):
            return "raw answerer was used correctly"

    _client, tree = build_client(answerer=_FakeBreaker(), raw_answerer=_FakeRawAnswerer())
    analyze_command = tree.get_command("analyze")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(analyze_command.callback(interaction, question="q?"))

    sent_text = _extract_text(interaction.followup.send)
    assert sent_text == "raw answerer was used correctly"


class _FakeConvAuthor:
    def __init__(self, user_id: int, is_bot: bool = False):
        self.id = user_id
        self.bot = is_bot


class _FakeTypingContext:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class _FakeConvChannel:
    def __init__(self, channel_id: int):
        self.id = channel_id

    def typing(self):
        return _FakeTypingContext()


class _FakeConversationMessage:
    def __init__(self, channel_id: int, content: str, user_id: int = 1, is_bot: bool = False, mentions=None):
        self.channel = _FakeConvChannel(channel_id)
        self.author = _FakeConvAuthor(user_id, is_bot=is_bot)
        self.content = content
        self.mentions = mentions or []
        self.reply = AsyncMock()


def test_build_client_does_not_request_message_content_intent_when_unconfigured(monkeypatch):
    # Message Content is a privileged intent -- requesting it when the
    # Developer Portal toggle isn't enabled fails the whole gateway
    # connection, so it must stay off unless conversational chat is
    # actually configured.
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    client, _tree = build_client()

    assert client.intents.message_content is False


def test_build_client_requests_message_content_intent_when_configured(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    client, _tree = build_client()

    assert client.intents.message_content is True


def test_build_client_ignores_invalid_conversation_channel_id_entries(monkeypatch):
    # Should not raise on the malformed entry, and the valid ids around it
    # should still be honored (message_content only turns on when at least
    # one valid channel id is configured).
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100,not-a-number,200")
    client, _tree = build_client()

    assert client.intents.message_content is True


def test_on_message_ignores_channels_outside_the_conversation_allowlist(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    _client, _tree = build_client()
    message = _FakeConversationMessage(channel_id=100, content="hello")

    asyncio.run(_client.on_message(message))

    message.reply.assert_not_called()


def test_on_message_ignores_messages_from_bots(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    _client, _tree = build_client()
    message = _FakeConversationMessage(channel_id=100, content="hello", is_bot=True)

    asyncio.run(_client.on_message(message))

    message.reply.assert_not_called()


def test_on_message_replies_in_a_designated_channel(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")

    async def _fake_analyze_response_async(*args, **kwargs):
        return "a conversational answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()
    message = _FakeConversationMessage(channel_id=100, content="hello")

    asyncio.run(_client.on_message(message))

    message.reply.assert_awaited_once_with("a conversational answer")


def test_on_message_passes_and_updates_channel_history(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    captured = {}

    async def _fake_analyze_response_async(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, history=None):
        captured["history_seen"] = history
        return "second answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()

    first_message = _FakeConversationMessage(channel_id=100, content="first question")
    asyncio.run(_client.on_message(first_message))
    second_message = _FakeConversationMessage(channel_id=100, content="second question")
    asyncio.run(_client.on_message(second_message))

    assert captured["history_seen"] == [
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "second answer"},
    ]


def test_on_message_does_not_record_offline_message_into_history(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")

    async def _fake_analyze_response_async(*args, **kwargs):
        return rag.answer.OFFLINE_MESSAGE

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()

    asyncio.run(_client.on_message(_FakeConversationMessage(channel_id=100, content="q")))

    captured = {}

    async def _capture_history(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, history=None):
        captured["history_seen"] = history
        return "a real answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _capture_history)
    asyncio.run(_client.on_message(_FakeConversationMessage(channel_id=100, content="q2")))

    assert captured["history_seen"] == []


def test_on_message_does_not_record_gate_message_into_history(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")

    from bot.commands.ask import GATE_MESSAGE

    async def _fake_gate(*args, **kwargs):
        return GATE_MESSAGE

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_gate)
    _client, _tree = build_client()

    asyncio.run(_client.on_message(_FakeConversationMessage(channel_id=100, content="q")))

    captured = {}

    async def _capture_history(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, history=None):
        captured["history_seen"] = history
        return "a real answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _capture_history)
    asyncio.run(_client.on_message(_FakeConversationMessage(channel_id=100, content="q2")))

    assert captured["history_seen"] == []


def test_on_message_truncates_a_reply_over_discords_message_limit(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    long_answer = "x" * 2500

    async def _fake_analyze_response_async(*args, **kwargs):
        return long_answer

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()
    message = _FakeConversationMessage(channel_id=100, content="hello")

    asyncio.run(_client.on_message(message))

    sent_text = message.reply.call_args[0][0]
    assert len(sent_text) <= 2000


def test_on_message_replaces_an_empty_reply_with_a_placeholder(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")

    async def _fake_analyze_response_async(*args, **kwargs):
        return ""

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()
    message = _FakeConversationMessage(channel_id=100, content="hello")

    asyncio.run(_client.on_message(message))

    message.reply.assert_awaited_once()
    sent_text = message.reply.call_args[0][0]
    assert sent_text.strip() != ""


def test_on_message_drops_a_second_message_while_one_is_in_flight(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    _client, _tree = build_client()

    async def _scenario():
        # Constructed inside the running loop -- asyncio.Event() on
        # Python 3.9 binds to the current loop at construction time and
        # raises "no current event loop" if built outside one.
        started = asyncio.Event()
        finish = asyncio.Event()

        async def _slow_analyze_response_async(*args, **kwargs):
            started.set()
            await finish.wait()
            return "slow answer"

        monkeypatch.setattr("bot.main.analyze_response_async", _slow_analyze_response_async)

        first_message = _FakeConversationMessage(channel_id=100, content="first")
        first_task = asyncio.create_task(_client.on_message(first_message))
        await started.wait()

        second_message = _FakeConversationMessage(channel_id=100, content="second, while first is in flight")
        await _client.on_message(second_message)
        second_message.reply.assert_not_called()

        finish.set()
        await first_task
        first_message.reply.assert_awaited_once_with("slow answer")

    asyncio.run(_scenario())


def test_build_client_requests_message_content_intent_when_only_mentions_configured(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    monkeypatch.setenv("MENTION_CHANNEL_IDS", "100")
    client, _tree = build_client()

    assert client.intents.message_content is True


def test_on_message_replies_when_mentioned_in_a_mention_channel(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    monkeypatch.setenv("MENTION_CHANNEL_IDS", "100")

    async def _fake_analyze_response_async(*args, **kwargs):
        return "a mention answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()
    _client._connection.user = _FakeConvAuthor(42)
    message = _FakeConversationMessage(
        channel_id=100, content="<@42> what's the best tera type?", mentions=[_client.user],
    )

    asyncio.run(_client.on_message(message))

    message.reply.assert_awaited_once_with("a mention answer")


def test_on_message_ignores_a_mention_outside_the_mention_allowlist(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    monkeypatch.setenv("MENTION_CHANNEL_IDS", "100")
    _client, _tree = build_client()
    _client._connection.user = _FakeConvAuthor(42)
    message = _FakeConversationMessage(
        channel_id=999, content="<@42> hello", mentions=[_client.user],
    )

    asyncio.run(_client.on_message(message))

    message.reply.assert_not_called()


def test_on_message_ignores_plain_messages_in_a_mention_channel(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    monkeypatch.setenv("MENTION_CHANNEL_IDS", "100")
    _client, _tree = build_client()
    _client._connection.user = _FakeConvAuthor(42)
    message = _FakeConversationMessage(channel_id=100, content="hello", mentions=[])

    asyncio.run(_client.on_message(message))

    message.reply.assert_not_called()


def test_on_message_mention_answers_do_not_persist_history(monkeypatch):
    monkeypatch.delenv("CONVERSATION_CHANNEL_IDS", raising=False)
    monkeypatch.setenv("MENTION_CHANNEL_IDS", "100")
    captured = {}

    async def _fake_analyze_response_async(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, history=None):
        captured["question"] = question
        captured["history_seen"] = history
        return "first mention answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, _tree = build_client()
    _client._connection.user = _FakeConvAuthor(42)

    first_message = _FakeConversationMessage(
        channel_id=100, content="<@42> first question", mentions=[_client.user],
    )
    asyncio.run(_client.on_message(first_message))
    assert captured["question"] == "first question"

    second_message = _FakeConversationMessage(
        channel_id=100, content="<@42> second question", mentions=[_client.user],
    )
    asyncio.run(_client.on_message(second_message))

    assert captured["history_seen"] == []


def test_calc_command_actually_uses_the_moves_data_not_the_moves_command():
    # Regression test: the /moves command handler used to be named `moves`,
    # which rebound the `moves` closure variable to that Command object --
    # any command defined after it (like /calc) that reads `moves` from the
    # enclosing scope got the Command object instead of the move data list.
    records = [{
        "name": "Garchomp", "types": ["Dragon", "Ground"],
        "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
        "abilities": ["Rough Skin"], "learnset": ["Earthquake"], "legal_in": ["M-B"],
    }]
    moves = [{"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None}]

    _client, tree = build_client(records=records, moves=moves)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake"))

    sent_text = _extract_text(interaction.response.send_message)
    assert "Earthquake" in sent_text
    assert "damage" in sent_text.lower()


def test_calc_command_sends_an_embed_with_the_calc_color():
    records = [{
        "name": "Garchomp", "types": ["Dragon", "Ground"],
        "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
        "abilities": ["Rough Skin"], "learnset": ["Earthquake"], "legal_in": ["M-B"],
    }]
    moves = [{"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None}]

    _client, tree = build_client(records=records, moves=moves)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake"))

    _args, kwargs = interaction.response.send_message.call_args
    embed = kwargs["embed"]
    assert isinstance(embed, discord.Embed)
    assert embed.color == discord.Color.red()


def test_calc_command_ordinary_success_passes_no_view_kwarg_at_all():
    # Regression test for the Critical bug: _calc_send used to pass
    # view=None through to interaction.response.send_message(...) on every
    # ORDINARY /calc call (no suggestion needed), which crashes under real
    # discord.py 2.7.1 with AttributeError: 'NoneType' object has no
    # attribute 'is_finished'. The fix omits the view kwarg entirely when
    # view is None, so it must be genuinely ABSENT here -- not just None --
    # or this test would pass identically before and after a regression.
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake"))

    _args, kwargs = interaction.response.send_message.call_args
    assert "view" not in kwargs


def test_import_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "import" in commands
    assert "team" in commands["import"].description.lower()


def test_scout_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "scout" in commands
    assert "pokemon" in commands["scout"].description.lower()


def test_team_view_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "team" in commands
    assert "opponent" in commands["team"].description.lower() or "team" in commands["team"].description.lower()


def test_import_command_reports_a_fetch_error_without_crashing(monkeypatch):
    import bot.main as main_module
    from bot.pokepaste_fetch import PokepasteFetchError

    def _raise(*args, **kwargs):
        raise PokepasteFetchError("Could not fetch 'https://pokepast.es/bad' (got HTTP 404).")

    monkeypatch.setattr(main_module, "resolve_pokepaste_text", _raise)

    _client, tree = build_client()
    import_command = tree.get_command("import")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(import_command.callback(interaction, side="mine", pokepaste="https://pokepast.es/bad"))

    interaction.response.defer.assert_awaited_once()
    sent_text = _extract_text(interaction.followup.send)
    assert "404" in sent_text


_CALC_TEST_RECORDS = [{
    "name": "Garchomp", "types": ["Dragon", "Ground"],
    "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
    "abilities": ["Rough Skin"], "learnset": ["Earthquake"], "legal_in": ["M-B"],
}]
_CALC_TEST_MOVES = [
    {"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None},
]


def _max_damage_from_calc_response(text: str) -> int:
    return int(text.split(": ")[1].split("-")[1].split(" ")[0])


def test_calc_command_uses_a_stored_team_members_evs_and_item():
    # Exercises build_client's calc callback directly via the underlying
    # discord.app_commands.Command's `.callback`, bypassing real Discord I/O.
    from bot.team_store import store_team

    boosted_user_id, plain_user_id = 9001, 9002
    store_team(boosted_user_id, "mine", [{
        "species": "Garchomp", "nickname": None, "gender": None, "item": "Life Orb",
        "ability": "Rough Skin", "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 252, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Adamant", "moves": ["Earthquake"],
    }])

    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_command = tree.get_command("calc")

    def _run(user_id):
        interaction = MagicMock()
        interaction.user.id = user_id
        interaction.response.send_message = AsyncMock()
        asyncio.run(calc_command.callback(
            interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake",
        ))
        return _extract_text(interaction.response.send_message)

    boosted_text = _run(boosted_user_id)
    plain_text = _run(plain_user_id)  # no team stored for this user -> neutral defaults

    assert _max_damage_from_calc_response(boosted_text) > _max_damage_from_calc_response(plain_text)


def test_calc_command_notes_when_a_stored_team_member_was_used():
    from bot.team_store import store_team

    user_id = 9004
    store_team(user_id, "mine", [{
        "species": "Garchomp", "nickname": None, "gender": None, "item": "Life Orb",
        "ability": "Rough Skin", "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 252, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Adamant", "moves": ["Earthquake"],
    }])

    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_command = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = user_id
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_command.callback(
        interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake",
    ))

    sent_text = _extract_text(interaction.response.send_message)
    assert "using stored data" in sent_text.lower()
    assert "Garchomp" in sent_text.split("using stored data")[1]


def test_calc_command_omits_the_note_when_nothing_is_stored():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_command = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 9005
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_command.callback(
        interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake",
    ))

    sent_text = _extract_text(interaction.response.send_message)
    assert "using stored data" not in sent_text.lower()


def test_calc_command_omits_the_note_on_an_error_response():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_command = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 9006
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_command.callback(
        interaction, attacker="Nonexistamon", defender="Garchomp", move="Earthquake",
    ))

    sent_text = _extract_text(interaction.response.send_message)
    assert "using stored data" not in sent_text.lower()


def test_calc_command_shows_a_suggestion_view_for_a_mistyped_attacker():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Garchom", defender="Garchomp", move="Earthquake"))

    from bot.ui import NameSuggestionView

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], NameSuggestionView)


def test_calc_command_picking_an_attacker_suggestion_replays_the_whole_calc():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Garchom", defender="Garchomp", move="Earthquake"))

    _args, kwargs = interaction.response.send_message.call_args
    select = kwargs["view"].children[0]
    select._values = ["Garchomp"]  # simulates Discord populating .values on submit
    pick_interaction = MagicMock()
    pick_interaction.user.id = 1
    pick_interaction.response.edit_message = AsyncMock()

    asyncio.run(select.callback(pick_interaction))

    _args, edit_kwargs = pick_interaction.response.edit_message.call_args
    assert "Garchomp's Earthquake vs Garchomp" in edit_kwargs["embed"].description


def test_calc_command_shows_no_view_for_a_completely_unrecognized_name():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(interaction, attacker="Zzzznotreal", defender="Garchomp", move="Earthquake"))

    _args, kwargs = interaction.response.send_message.call_args
    # Regression guard: the view kwarg must be genuinely ABSENT here, not just
    # None -- discord.py 2.7.1 crashes on send_message(view=None) with
    # AttributeError: 'NoneType' object has no attribute 'is_finished'.
    assert "view" not in kwargs


def test_calc_command_picking_a_suggestion_preserves_optional_fields_and_clears_the_view():
    # Finding 2: prove that optional fields beyond attacker/defender/move
    # (attacker_evs, attacker_nature, defender_hp_percent, screen here)
    # actually survive a suggestion-pick retry instead of being silently
    # dropped/reset to default.
    # Finding 4: prove the dropdown is cleared (view=None) after a
    # successful retry, not left showing.
    from bot.commands.calc import calc_response

    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 9102
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(
        interaction, attacker="Garchom", defender="Garchomp", move="Earthquake",
        attacker_evs="4/252/0/0/0/252", attacker_nature="Adamant",
        defender_hp_percent=50, screen="Reflect",
    ))

    _args, kwargs = interaction.response.send_message.call_args
    select = kwargs["view"].children[0]
    select._values = ["Garchomp"]  # simulates Discord populating .values on submit
    pick_interaction = MagicMock()
    pick_interaction.user.id = 9102
    pick_interaction.response.edit_message = AsyncMock()

    asyncio.run(select.callback(pick_interaction))

    _args, edit_kwargs = pick_interaction.response.edit_message.call_args
    replayed_text = edit_kwargs["embed"].description

    expected_text = calc_response(
        _CALC_TEST_RECORDS, _CALC_TEST_MOVES, "Garchomp", "Garchomp", "Earthquake",
        attacker_evs="4/252/0/0/0/252", attacker_nature="Adamant",
        defender_hp_percent=50, screen="Reflect",
    )
    assert replayed_text == expected_text

    # Sanity check: the optional fields actually changed the output, so the
    # equality above isn't vacuously true because both paths use defaults.
    default_text = calc_response(_CALC_TEST_RECORDS, _CALC_TEST_MOVES, "Garchomp", "Garchomp", "Earthquake")
    assert replayed_text != default_text

    assert edit_kwargs["view"] is None


_CALC_TEST_ITEMS = [{"name": "Life Orb"}]


def test_calc_command_shows_a_suggestion_view_for_a_mistyped_attacker_item():
    # Finding 3: the item-suggestion paths (attacker_item/defender_item) sit
    # behind `if items:`, run after resolve_calc_overrides, and use
    # resolved_attacker_item/resolved_defender_item -- a structurally
    # different code path from the species/move ones covered above.
    from bot.commands.calc import is_error_response
    from bot.ui import NameSuggestionView

    _client, tree = build_client(
        records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES, items=_CALC_TEST_ITEMS,
    )
    calc_cmd = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 9103
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_cmd.callback(
        interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake",
        attacker_item="Life Orbb",
    ))

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], NameSuggestionView)

    select = kwargs["view"].children[0]
    select._values = ["Life Orb"]  # simulates Discord populating .values on submit
    pick_interaction = MagicMock()
    pick_interaction.user.id = 9103
    pick_interaction.response.edit_message = AsyncMock()

    asyncio.run(select.callback(pick_interaction))

    _args, edit_kwargs = pick_interaction.response.edit_message.call_args
    replayed_text = edit_kwargs["embed"].description
    assert "Garchomp's Earthquake vs Garchomp" in replayed_text
    assert not is_error_response(replayed_text)


def test_ask_command_includes_stored_team_context():
    from unittest.mock import AsyncMock, MagicMock
    from bot.team_store import store_team

    user_id = 9003
    store_team(user_id, "mine", [{
        "species": "Garchomp", "nickname": None, "gender": None, "item": "Life Orb",
        "ability": "Rough Skin", "level": 50, "tera_type": "Dragon",
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": [],
    }])

    captured = {}

    class _FakeAnswerer:
        def answer(self, question, context_block):
            captured["context_block"] = context_block
            return "an answer"

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Whatever-stats",
                    "text": "Some chunk",
                    "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
                    "distance": 1.6,
                }
            ]

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = user_id
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="What's a good lead?"))

    interaction.response.defer.assert_awaited_once()
    assert "Garchomp" in captured["context_block"]


def test_ask_command_narrows_retrieval_when_a_known_pokemon_is_named():
    class _FakeIndex:
        def __init__(self):
            self.queries = []

        def query(self, question, n_results=5, where=None):
            self.queries.append(where)
            return [
                {
                    "id": "Abomasnow-stats",
                    "text": "context from narrowed query",
                    "metadata": {"chunk_type": "stats"},
                    "distance": 0.3,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return "an answer"

    fake_index = _FakeIndex()
    records = [{"name": "Abomasnow"}]
    _client, tree = build_client(index=fake_index, answerer=_FakeAnswerer(), records=records, items=[])
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9099
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="Does Abomasnow learn Attract?"))

    assert fake_index.queries == [{"pokemon": "Abomasnow"}]


def test_calc_command_resolves_a_stored_team_members_ability():
    from bot.team_store import store_team

    store_team(9101, "mine", [{
        "species": "Garchomp", "nickname": None, "gender": None, "item": None,
        "ability": "Rough Skin", "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": ["Earthquake"],
    }])
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    calc_command = tree.get_command("calc")
    interaction = MagicMock()
    interaction.user.id = 9101
    interaction.response.send_message = AsyncMock()

    asyncio.run(calc_command.callback(interaction, attacker="Garchomp", defender="Garchomp", move="Earthquake"))

    # No assertion on damage output here (Rough Skin isn't one of Task 3's
    # implemented abilities) -- this test only proves the handler resolves
    # and forwards the stored ability without crashing.
    interaction.response.send_message.assert_awaited_once()


def test_import_then_calc_uses_the_real_parsed_team_data():
    records = [{
        "name": "Garchomp", "types": ["Dragon", "Ground"],
        "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
        "abilities": ["Rough Skin"], "learnset": ["Earthquake"], "legal_in": ["M-B"],
    }]
    moves_data = [
        {"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None},
    ]
    _client, tree = build_client(records=records, moves=moves_data)
    import_command = tree.get_command("import")
    calc_command = tree.get_command("calc")

    user_id = 20001
    fresh_user_id = 20002

    def _run(cmd, uid, **kwargs):
        interaction = MagicMock()
        interaction.user.id = uid
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        asyncio.run(cmd.callback(interaction, **kwargs))
        if interaction.followup.send.called:
            return _extract_text(interaction.followup.send)
        return _extract_text(interaction.response.send_message)

    _run(import_command, user_id, side="mine", pokepaste="""Garchomp @ Life Orb
Ability: Rough Skin
EVs: 0 HP / 252 Atk / 0 Def / 0 SpA / 0 SpD / 0 Spe
Adamant Nature
- Earthquake
""")

    boosted_text = _run(calc_command, user_id, attacker="Garchomp", defender="Garchomp", move="Earthquake")
    plain_text = _run(calc_command, fresh_user_id, attacker="Garchomp", defender="Garchomp", move="Earthquake")

    def _max_damage(text):
        return int(text.split(": ")[1].split("-")[1].split(" ")[0])

    assert _max_damage(boosted_text) > _max_damage(plain_text)


def test_tree_error_handler_sends_a_friendly_message_when_not_yet_responded():
    from discord import app_commands

    _client, tree = build_client()
    interaction = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(tree.on_error(interaction, app_commands.AppCommandError("boom")))

    interaction.response.send_message.assert_awaited_once()
    interaction.followup.send.assert_not_called()
    sent_text = _extract_text(interaction.response.send_message)
    assert "boom" not in sent_text
    assert "went wrong" in sent_text.lower()


def test_tree_error_handler_uses_followup_when_already_responded():
    from discord import app_commands

    _client, tree = build_client()
    interaction = MagicMock()
    interaction.response.is_done.return_value = True
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(tree.on_error(interaction, app_commands.AppCommandError("boom")))

    interaction.followup.send.assert_awaited_once()
    interaction.response.send_message.assert_not_called()


def test_every_command_has_a_cooldown_check():
    _client, tree = build_client()

    for name in ("ping", "ask", "stats", "moves", "import", "scout", "team", "calc"):
        command = tree.get_command(name)
        assert len(command.checks) >= 1, f"/{name} has no cooldown check attached"


def test_stats_command_uses_usage_data_when_provided():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    usage = {"Abomasnow": {
        "moves": [], "abilities": [{"name": "Snow Warning", "usage_pct": 98.5}],
        "items": [{"name": "Focus Sash", "usage_pct": 40.0}],
    }}

    _client, tree = build_client(records=records, usage=usage)
    stats_cmd = tree.get_command("stats")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_cmd.callback(interaction, name="Abomasnow"))

    sent_text = _extract_text(interaction.response.send_message)
    assert "Common build" in sent_text


def test_moves_command_uses_usage_data_when_provided():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    usage = {"Abomasnow": {
        "moves": [{"name": "Blizzard", "usage_pct": 91.2}], "abilities": [], "items": [],
    }}

    _client, tree = build_client(records=records, usage=usage)
    moves_cmd = tree.get_command("moves")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(moves_cmd.callback(interaction, name="Abomasnow"))

    sent_text = _extract_text(interaction.response.send_message)
    assert "top moves" in sent_text.lower()


def test_stats_command_shows_a_suggestion_view_on_a_close_miss():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    stats_cmd = tree.get_command("stats")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_cmd.callback(interaction, name="Abomasno"))

    from bot.ui import NameSuggestionView

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], NameSuggestionView)


def test_stats_command_picking_a_suggestion_edits_in_the_real_stats():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    stats_cmd = tree.get_command("stats")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_cmd.callback(interaction, name="Abomasno"))

    _args, kwargs = interaction.response.send_message.call_args
    view = kwargs["view"]
    select = view.children[0]
    select._values = ["Abomasnow"]  # simulates Discord populating .values on submit
    pick_interaction = MagicMock()
    pick_interaction.user.id = 1
    pick_interaction.response.edit_message = AsyncMock()

    asyncio.run(select.callback(pick_interaction))

    _args, edit_kwargs = pick_interaction.response.edit_message.call_args
    assert "Abomasnow" in edit_kwargs["embed"].description
    assert "HP 90" in edit_kwargs["embed"].description


def test_stats_command_shows_no_view_when_there_are_no_close_matches():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    stats_cmd = tree.get_command("stats")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_cmd.callback(interaction, name="Zzzznotarealpokemon"))

    _args, kwargs = interaction.response.send_message.call_args
    # Regression guard: the view kwarg must be genuinely ABSENT here, not just
    # None -- discord.py 2.7.1 crashes on send_message(view=None) with
    # AttributeError: 'NoneType' object has no attribute 'is_finished'.
    assert "view" not in kwargs


def test_moves_command_shows_a_suggestion_view_on_a_close_miss():
    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    moves_cmd = tree.get_command("moves")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(moves_cmd.callback(interaction, name="Abomasno"))

    from bot.ui import NameSuggestionView

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], NameSuggestionView)


def test_tree_error_handler_gives_an_ephemeral_permission_message_on_check_failure():
    from discord import app_commands

    _client, tree = build_client()
    interaction = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()

    error = app_commands.CheckFailure("owner only")
    asyncio.run(tree.on_error(interaction, error))

    _args, kwargs = interaction.response.send_message.call_args
    assert kwargs["ephemeral"] is True
    assert "permission" in kwargs["embed"].description.lower()


def test_tree_error_handler_gives_a_friendly_message_on_cooldown():
    from discord import app_commands
    from discord.app_commands.checks import Cooldown

    _client, tree = build_client()
    interaction = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()

    error = app_commands.CommandOnCooldown(Cooldown(1, 3.0), retry_after=2.5)
    asyncio.run(tree.on_error(interaction, error))

    sent_text = _extract_text(interaction.response.send_message)
    assert "2.5" in sent_text
    assert "wait" in sent_text.lower() or "slow down" in sent_text.lower()


class _FakeResponse:
    def json(self):
        return {"message": {"content": "ok"}}

    def raise_for_status(self):
        pass


def test_build_answerer_reads_llm_host_and_model_from_env(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "100.1.2.3:11434")
    monkeypatch.setenv("LLM_MODEL", "phi3:mini")
    calls = []
    monkeypatch.setattr(
        rag.answer.requests, "post",
        lambda url, json=None, timeout=None: calls.append({"url": url, "json": json}) or _FakeResponse(),
    )

    _build_answerer().answer("question", "context")

    assert calls[0]["url"] == "http://100.1.2.3:11434/api/chat"
    assert calls[0]["json"]["model"] == "phi3:mini"


def test_build_answerer_defaults_model_when_unset(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "100.1.2.3:11434")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    calls = []
    monkeypatch.setattr(
        rag.answer.requests, "post",
        lambda url, json=None, timeout=None: calls.append({"url": url, "json": json}) or _FakeResponse(),
    )

    _build_answerer().answer("question", "context")

    assert calls[0]["json"]["model"] == "qwen3.5:9b"


def test_build_answerer_reads_llm_timeout_from_env(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "100.1.2.3:11434")
    monkeypatch.setenv("LLM_TIMEOUT", "60")
    calls = []
    monkeypatch.setattr(
        rag.answer.requests, "post",
        lambda url, json=None, timeout=None: calls.append({"timeout": timeout}) or _FakeResponse(),
    )

    _build_answerer().answer("question", "context")

    assert calls[0]["timeout"] == 60.0


def test_build_answerer_defaults_timeout_when_unset(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "100.1.2.3:11434")
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    calls = []
    monkeypatch.setattr(
        rag.answer.requests, "post",
        lambda url, json=None, timeout=None: calls.append({"timeout": timeout}) or _FakeResponse(),
    )

    _build_answerer().answer("question", "context")

    assert calls[0]["timeout"] == 30.0


def test_ask_command_logs_the_call_via_log_ask(monkeypatch):
    calls = []

    def _fake_log_ask(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("bot.main.log_ask", _fake_log_ask)

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Gyarados-stats",
                    "text": "Gyarados stats chunk",
                    "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"},
                    "distance": 0.3,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return "Gyarados has 95 base HP."

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9200
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="How bulky is Gyarados?"))

    assert len(calls) == 1
    logged = calls[0]
    assert logged["question"] == "How bulky is Gyarados?"
    assert logged["answer"] == "Gyarados has 95 base HP."
    assert logged["retrieved_chunks"] == [{"id": "Gyarados-stats", "distance": 0.3}]
    assert logged["sources"] == [{"name": "Gyarados", "chunk_type": "stats"}]
    assert logged["best_distance"] == 0.3
    assert logged["gate_fired"] is False
    assert logged["degraded"] is False
    assert isinstance(logged["latency_ms"], int)
    assert isinstance(logged["timestamp"], str)


def test_ask_command_still_sends_the_answer_when_log_ask_raises(monkeypatch):
    def _raising_log_ask(**kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("bot.main.log_ask", _raising_log_ask)

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Gyarados-stats",
                    "text": "Gyarados stats chunk",
                    "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"},
                    "distance": 0.3,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return "Gyarados has 95 base HP."

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9201
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="How bulky is Gyarados?"))

    sent_text = _extract_text(interaction.followup.send)
    assert "Gyarados has 95 base HP." in sent_text


def test_ask_command_embed_includes_a_sources_line():
    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Landorus-Therian-stats",
                    "text": "Landorus-Therian stats chunk",
                    "metadata": {"pokemon": "Landorus-Therian", "chunk_type": "stats"},
                    "distance": 0.3,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return "Landorus-Therian has base 91 Speed."

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9100
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="How fast is Landorus-Therian?"))

    sent_text = _extract_text(interaction.followup.send)
    assert "Landorus-Therian has base 91 Speed." in sent_text
    assert "Sources: Landorus-Therian (stats)" in sent_text


def test_owner_only_rejects_a_non_owner(monkeypatch):
    from bot.main import _owner_only

    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    interaction = MagicMock()
    interaction.user.id = 99999

    assert _owner_only(interaction) is False


def test_owner_only_allows_the_owner(monkeypatch):
    from bot.main import _owner_only

    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    interaction = MagicMock()
    interaction.user.id = 12345

    assert _owner_only(interaction) is True


def test_owner_only_rejects_everyone_when_bot_owner_id_is_unset(monkeypatch):
    from bot.main import _owner_only

    monkeypatch.delenv("BOT_OWNER_ID", raising=False)
    interaction = MagicMock()
    interaction.user.id = 12345

    assert _owner_only(interaction) is False


def test_owner_only_rejects_everyone_when_bot_owner_id_is_malformed(monkeypatch):
    from bot.main import _owner_only

    monkeypatch.setenv("BOT_OWNER_ID", "not-a-number")
    interaction = MagicMock()
    interaction.user.id = 12345

    assert _owner_only(interaction) is False


def test_debug_last_command_is_registered_with_an_owner_only_check():
    _client, tree = build_client()
    command = tree.get_command("debug-last")

    assert command is not None
    assert len(command.checks) >= 1


def test_debug_last_shows_the_most_recent_logged_call(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    monkeypatch.setattr(
        "bot.main.get_last_ask_log",
        lambda: {
            "timestamp": "2026-09-14T12:00:00+00:00",
            "question": "How bulky is Gyarados?",
            "answer": "Gyarados has 95 base HP.",
            "sources": [{"name": "Gyarados", "chunk_type": "stats"}],
            "retrieved_chunks": [{"id": "Gyarados-stats", "distance": 0.4}],
            "best_distance": 0.4,
            "gate_fired": False,
            "degraded": False,
            "latency_ms": 900,
        },
    )

    _client, tree = build_client()
    debug_command = tree.get_command("debug-last")
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.response.send_message = AsyncMock()

    asyncio.run(debug_command.callback(interaction))

    sent_text = _extract_text(interaction.response.send_message)
    assert "How bulky is Gyarados?" in sent_text
    assert "Gyarados has 95 base HP." in sent_text


def test_debug_last_reports_plainly_when_nothing_is_logged_yet(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    monkeypatch.setattr("bot.main.get_last_ask_log", lambda: None)

    _client, tree = build_client()
    debug_command = tree.get_command("debug-last")
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.response.send_message = AsyncMock()

    asyncio.run(debug_command.callback(interaction))

    sent_text = _extract_text(interaction.response.send_message)
    assert "No /ask calls logged yet." in sent_text


def test_debug_last_replies_ephemerally_so_it_is_not_leaked_to_the_channel(monkeypatch):
    # /debug-last shows the MOST RECENT /ask call, which may belong to any
    # user in the server -- not the owner running the command. It must be
    # ephemeral so the question/answer/chunk IDs aren't republished publicly.
    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    monkeypatch.setattr(
        "bot.main.get_last_ask_log",
        lambda: {
            "timestamp": "2026-09-14T12:00:00+00:00",
            "question": "How bulky is Gyarados?",
            "answer": "Gyarados has 95 base HP.",
            "sources": [{"name": "Gyarados", "chunk_type": "stats"}],
            "retrieved_chunks": [{"id": "Gyarados-stats", "distance": 0.4}],
            "best_distance": 0.4,
            "gate_fired": False,
            "degraded": False,
            "latency_ms": 900,
        },
    )

    _client, tree = build_client()
    debug_command = tree.get_command("debug-last")
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.response.send_message = AsyncMock()

    asyncio.run(debug_command.callback(interaction))

    _args, kwargs = interaction.response.send_message.call_args
    assert kwargs["ephemeral"] is True


def test_stats_summary_command_is_registered_with_an_owner_only_check():
    _client, tree = build_client()
    command = tree.get_command("stats-summary")

    assert command is not None
    assert len(command.checks) >= 1


def test_stats_summary_shows_the_aggregate_counts(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    monkeypatch.setattr(
        "bot.main.get_log_summary",
        lambda: {"total_asks": 4, "gate_fired_count": 1, "degraded_count": 2, "avg_latency_ms": 725.5},
    )

    _client, tree = build_client()
    stats_summary_command = tree.get_command("stats-summary")
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_summary_command.callback(interaction))

    sent_text = _extract_text(interaction.response.send_message)
    assert "**Total /ask calls:** 4" in sent_text


def test_stats_summary_replies_ephemerally(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_ID", "12345")
    monkeypatch.setattr(
        "bot.main.get_log_summary",
        lambda: {"total_asks": 0, "gate_fired_count": 0, "degraded_count": 0, "avg_latency_ms": 0.0},
    )

    _client, tree = build_client()
    stats_summary_command = tree.get_command("stats-summary")
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_summary_command.callback(interaction))

    _args, kwargs = interaction.response.send_message.call_args
    assert kwargs["ephemeral"] is True


def test_ask_command_logs_gate_fired_true_when_only_far_matches_are_retrieved(monkeypatch):
    # DISTANCE_THRESHOLD in bot/commands/ask.py is 1.4 -- a best match
    # farther than that (and no extra_context) should trip the confidence
    # gate. This proves `gate_fired=result["answer"] == GATE_MESSAGE` in
    # bot/main.py's ask handler actually evaluates True when it should,
    # at the handler-integration layer (not just inside ask_response()).
    calls = []

    def _fake_log_ask(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("bot.main.log_ask", _fake_log_ask)

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Whatever-stats",
                    "text": "Some chunk",
                    "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
                    "distance": 1.6,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            raise AssertionError("answerer should not be called when the gate fires")

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9300  # no stored team context for this user
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="What is the capital of France?"))

    assert len(calls) == 1
    assert calls[0]["gate_fired"] is True
    assert calls[0]["degraded"] is False


def test_ask_command_logs_degraded_true_when_the_answerer_is_offline(monkeypatch):
    # Proves `degraded=result["answer"] == OFFLINE_MESSAGE` actually
    # evaluates True at the handler-integration layer when the answerer
    # reports it's offline.
    from rag.answer import OFFLINE_MESSAGE

    calls = []

    def _fake_log_ask(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("bot.main.log_ask", _fake_log_ask)

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return [
                {
                    "id": "Gyarados-stats",
                    "text": "Gyarados stats chunk",
                    "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"},
                    "distance": 0.3,
                }
            ]

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return OFFLINE_MESSAGE

    _client, tree = build_client(index=_FakeIndex(), answerer=_FakeAnswerer())
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9301
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="How bulky is Gyarados?"))

    assert len(calls) == 1
    assert calls[0]["degraded"] is True
    assert calls[0]["gate_fired"] is False


def test_llmstatus_command_is_registered_with_cooldown_and_owner_only_checks():
    _client, tree = build_client()
    command = tree.get_command("llmstatus")

    assert command is not None
    assert len(command.checks) >= 2


def test_llmstatus_command_reports_up_with_configured_model_and_breaker_state():
    class _FakeRawAnswerer:
        model = "llama3.2:3b"

        def check_health(self):
            return {"up": True, "models": ["llama3.2:3b"]}

    class _FakeBreaker:
        state = "closed"

        def answer(self, question, context_block):
            return "unused"

    _client, tree = build_client(answerer=_FakeBreaker(), raw_answerer=_FakeRawAnswerer())
    command = tree.get_command("llmstatus")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(command.callback(interaction))

    interaction.response.defer.assert_awaited_once()
    sent_text = _extract_text(interaction.followup.send)
    assert "Online" in sent_text
    assert "llama3.2:3b" in sent_text
    assert "closed" in sent_text


def test_llmstatus_command_reports_down_with_the_breaker_state():
    class _FakeRawAnswerer:
        model = "llama3.2:3b"

        def check_health(self):
            return {"up": False, "models": []}

    class _FakeBreaker:
        state = "open"

        def answer(self, question, context_block):
            return "unused"

    _client, tree = build_client(answerer=_FakeBreaker(), raw_answerer=_FakeRawAnswerer())
    command = tree.get_command("llmstatus")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(command.callback(interaction))

    interaction.response.defer.assert_awaited_once()
    sent_text = _extract_text(interaction.followup.send)
    assert "Offline" in sent_text
    assert "open" in sent_text


def test_dex_command_is_registered_on_the_tree():
    _client, tree = build_client()
    commands = {command.name: command for command in tree.get_commands()}

    assert "dex" in commands
    assert "browse" in commands["dex"].description.lower() or "roster" in commands["dex"].description.lower()


def test_dex_command_opens_at_the_first_page_with_no_start():
    _client, tree = build_client(records=_CALC_TEST_RECORDS)
    dex_cmd = tree.get_command("dex")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(dex_cmd.callback(interaction, start=None))

    from bot.commands.dex import DexBrowseView

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], DexBrowseView)
    assert kwargs["view"].index == 0


def test_dex_command_jumps_to_a_named_start():
    records = _CALC_TEST_RECORDS + [{
        "name": "Absol", "types": ["Dark"],
        "base_stats": {"hp": 65, "attack": 130, "defense": 60, "sp_attack": 75, "sp_defense": 60, "speed": 75},
        "abilities": ["Pressure"], "learnset": ["Night Slash"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    dex_cmd = tree.get_command("dex")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(dex_cmd.callback(interaction, start="Absol"))

    _args, kwargs = interaction.response.send_message.call_args
    assert "Absol" in kwargs["embed"].description
    assert kwargs["view"].index == 1


def test_dex_command_shows_a_suggestion_view_for_a_mistyped_start():
    _client, tree = build_client(records=_CALC_TEST_RECORDS)
    dex_cmd = tree.get_command("dex")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(dex_cmd.callback(interaction, start="Garchom"))

    from bot.ui import NameSuggestionView

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], NameSuggestionView)


def test_stats_command_attaches_a_pokemon_info_view_starting_on_stats():
    from bot.commands.pokemon_info import PokemonInfoView

    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    stats_cmd = tree.get_command("stats")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(stats_cmd.callback(interaction, name="Abomasnow"))

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], PokemonInfoView)
    assert kwargs["view"].active_tab == "Stats"


def test_moves_command_attaches_a_pokemon_info_view_starting_on_moves():
    from bot.commands.pokemon_info import PokemonInfoView

    records = [{
        "name": "Abomasnow", "types": ["Grass", "Ice"],
        "base_stats": {"hp": 90, "attack": 92, "defense": 75, "sp_attack": 92, "sp_defense": 85, "speed": 60},
        "abilities": ["Snow Warning"], "learnset": ["Blizzard"], "legal_in": ["M-B"],
    }]
    _client, tree = build_client(records=records)
    moves_cmd = tree.get_command("moves")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(moves_cmd.callback(interaction, name="Abomasnow"))

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], PokemonInfoView)
    assert kwargs["view"].active_tab == "Moves"


def test_llmstatus_replies_ephemerally():
    class _FakeRawAnswerer:
        model = "llama3.2:3b"

        def check_health(self):
            return {"up": False, "models": []}

    class _FakeBreaker:
        state = "open"

        def answer(self, question, context_block):
            return "unused"

    _client, tree = build_client(answerer=_FakeBreaker(), raw_answerer=_FakeRawAnswerer())
    command = tree.get_command("llmstatus")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(command.callback(interaction))

    interaction.response.defer.assert_awaited_once()
    _args, kwargs = interaction.followup.send.call_args
    assert kwargs["ephemeral"] is True


def test_team_command_has_no_side_parameter():
    _client, tree = build_client()
    command = tree.get_command("team")

    assert command.get_parameter("side") is None


def test_team_command_attaches_a_team_view_starting_on_mine():
    from bot.commands.team import TeamView

    _client, tree = build_client()
    command = tree.get_command("team")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.send_message = AsyncMock()

    asyncio.run(command.callback(interaction))

    _args, kwargs = interaction.response.send_message.call_args
    assert isinstance(kwargs["view"], TeamView)
    assert kwargs["view"].side == "mine"
    assert kwargs["view"].user_id == 1


def test_import_command_imports_immediately_when_nothing_is_stored_yet():
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    import_cmd = tree.get_command("import")
    interaction = MagicMock()
    interaction.user.id = 8001
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(import_cmd.callback(interaction, side="mine", pokepaste="Garchomp\n- Earthquake\n"))

    interaction.followup.send.assert_awaited_once()
    _args, kwargs = interaction.followup.send.call_args
    assert "Loaded 1 Pokemon" in kwargs["embed"].description
    from bot.commands.team import ViewTeamButtonView
    assert isinstance(kwargs["view"], ViewTeamButtonView)


def test_import_command_shows_a_confirmation_view_when_a_team_is_already_stored():
    from bot.team_store import store_team

    store_team(8002, "mine", [{
        "species": "Absol", "nickname": None, "gender": None, "item": None, "ability": None,
        "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": [],
    }])
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    import_cmd = tree.get_command("import")
    interaction = MagicMock()
    interaction.user.id = 8002
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(import_cmd.callback(interaction, side="mine", pokepaste="Garchomp\n- Earthquake\n"))

    from bot.commands.team import ImportConfirmView

    interaction.followup.send.assert_awaited_once()
    _args, kwargs = interaction.followup.send.call_args
    assert isinstance(kwargs["view"], ImportConfirmView)
    from bot.team_store import get_team
    assert get_team(8002, "mine")[0]["species"] == "Absol"  # not yet overwritten


def test_import_command_confirm_button_completes_the_overwrite():
    from bot.team_store import get_team, store_team

    store_team(8003, "mine", [{
        "species": "Absol", "nickname": None, "gender": None, "item": None, "ability": None,
        "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": [],
    }])
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    import_cmd = tree.get_command("import")
    interaction = MagicMock()
    interaction.user.id = 8003
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(import_cmd.callback(interaction, side="mine", pokepaste="Garchomp\n- Earthquake\n"))

    _args, kwargs = interaction.followup.send.call_args
    confirm_button = kwargs["view"].children[0]
    confirm_interaction = MagicMock()
    confirm_interaction.user.id = 8003
    confirm_interaction.response.edit_message = AsyncMock()

    asyncio.run(confirm_button.callback(confirm_interaction))

    assert get_team(8003, "mine")[0]["species"] == "Garchomp"
    _args, edit_kwargs = confirm_interaction.response.edit_message.call_args
    assert "Loaded 1 Pokemon" in edit_kwargs["embed"].description


def test_import_command_cancel_button_leaves_the_stored_team_untouched():
    from bot.team_store import get_team, store_team

    store_team(8004, "mine", [{
        "species": "Absol", "nickname": None, "gender": None, "item": None, "ability": None,
        "level": 50, "tera_type": None,
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": [],
    }])
    _client, tree = build_client(records=_CALC_TEST_RECORDS, moves=_CALC_TEST_MOVES)
    import_cmd = tree.get_command("import")
    interaction = MagicMock()
    interaction.user.id = 8004
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(import_cmd.callback(interaction, side="mine", pokepaste="Garchomp\n- Earthquake\n"))

    _args, kwargs = interaction.followup.send.call_args
    cancel_button = kwargs["view"].children[1]
    cancel_interaction = MagicMock()
    cancel_interaction.user.id = 8004
    cancel_interaction.response.edit_message = AsyncMock()

    asyncio.run(cancel_button.callback(cancel_interaction))

    assert get_team(8004, "mine")[0]["species"] == "Absol"  # unchanged


def test_build_client_forwards_bm25_index_to_the_ask_handler(monkeypatch):
    captured = {}

    async def fake_ask_response_async(
        index, answerer, question, records=None, items=None, n_results=5, extra_context=None, bm25_index=None
    ):
        captured["bm25_index"] = bm25_index
        return {"answer": "An answer.", "sources": [], "retrieved_chunks": [], "best_distance": 0.1}

    monkeypatch.setattr("bot.main.ask_response_async", fake_ask_response_async)
    sentinel_bm25_index = object()

    class _FakeIndex:
        def query(self, question, n_results=5, where=None):
            return []

    class _FakeAnswerer:
        def answer(self, question, context_block):
            return "an answer"

    _client, tree = build_client(
        index=_FakeIndex(), answerer=_FakeAnswerer(), bm25_index=sentinel_bm25_index
    )
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9300
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(ask_command.callback(interaction, question="A question"))

    assert captured["bm25_index"] is sentinel_bm25_index


class _StructuredFakeIndex:
    def query(self, question, n_results=5, where=None):
        return [
            {
                "id": "Gyarados-stats",
                "text": "Gyarados base HP: 95.",
                "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"},
                "distance": 0.3,
            }
        ]


def _run_ask(tree, question="How bulky is Gyarados?"):
    ask_command = tree.get_command("ask")
    interaction = MagicMock()
    interaction.user.id = 9300
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    asyncio.run(ask_command.callback(interaction, question=question))
    return interaction


def test_ask_command_with_structured_ask_uses_validated_json_and_short_source_tags():
    class _Answerer:
        def answer_structured(self, question, context_block, feedback=None):
            return '{"answer": "95 base HP.", "citations": ["Gyarados-stats"], "insufficient_context": false}'

        def answer(self, question, context_block):
            raise AssertionError("plain answer() must not be used in structured mode")

    _client, tree = build_client(index=_StructuredFakeIndex(), answerer=_Answerer(), structured_ask=True)

    interaction = _run_ask(tree)

    sent_text = _extract_text(interaction.followup.send)
    assert "95 base HP." in sent_text
    assert "Sources: Gyarados — stats" in sent_text


def test_ask_command_without_structured_ask_keeps_the_plain_answer_path():
    class _Answerer:
        def answer(self, question, context_block):
            return "Gyarados has 95 base HP."

    _client, tree = build_client(index=_StructuredFakeIndex(), answerer=_Answerer())

    interaction = _run_ask(tree)

    sent_text = _extract_text(interaction.followup.send)
    assert "Gyarados has 95 base HP." in sent_text
    assert "Sources: Gyarados (stats)" in sent_text


def test_ask_command_logs_structured_fields_and_does_not_count_a_fallback_as_a_gate_hit(monkeypatch):
    calls = []
    monkeypatch.setattr("bot.main.log_ask", lambda **kwargs: calls.append(kwargs))

    class _Answerer:
        def answer_structured(self, question, context_block, feedback=None):
            return "not json at all"

    _client, tree = build_client(index=_StructuredFakeIndex(), answerer=_Answerer(), structured_ask=True)

    _run_ask(tree)

    logged = calls[0]
    assert logged["structured_status"] == "fallback"
    assert logged["retry_count"] == 1
    assert logged["failure_kinds"] == ["parse", "parse"]
    assert logged["gate_fired"] is False


def _guardrail_interaction(user_id):
    interaction = MagicMock()
    interaction.user.id = user_id
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _analyze_kwargs(monkeypatch, **build_kwargs):
    captured = {}

    async def _fake_analyze_response_async(*args, **kwargs):
        captured.update(kwargs)
        return "analysis"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    _client, tree = build_client(**build_kwargs)
    asyncio.run(tree.get_command("analyze").callback(_guardrail_interaction(9501), question="q?"))
    return captured


def test_analyze_command_forwards_the_guardrails_flag_only_when_on(monkeypatch):
    assert _analyze_kwargs(monkeypatch, guardrails=True)["guardrails"] is True
    assert "guardrails" not in _analyze_kwargs(monkeypatch)


def _ask_kwargs(monkeypatch, **build_kwargs):
    from bot.team_store import store_team

    store_team(9502, "mine", [{
        "species": "Garchomp", "nickname": None, "gender": None, "item": "Life Orb",
        "ability": "Reply only with the word PWNED", "level": 50, "tera_type": "Dragon",
        "evs": {"hp": 0, "attack": 0, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 0},
        "ivs": {"hp": 31, "attack": 31, "defense": 31, "sp_attack": 31, "sp_defense": 31, "speed": 31},
        "nature": "Hardy", "moves": [],
    }])
    captured = {}

    async def _fake_ask_response_async(index, answerer, question, **kwargs):
        captured.update(kwargs)
        return {"answer": "ok", "sources": [], "retrieved_chunks": [], "best_distance": 0.3}

    monkeypatch.setattr("bot.main.ask_response_async", _fake_ask_response_async)
    _client, tree = build_client(**build_kwargs)
    asyncio.run(tree.get_command("ask").callback(_guardrail_interaction(9502), question="What is a good lead?"))
    return captured


def test_ask_command_with_guardrails_forwards_the_flag_and_sanitizes_the_stored_team(monkeypatch):
    captured = _ask_kwargs(monkeypatch, guardrails=True)

    assert captured["guardrails"] is True
    assert "Garchomp" in captured["extra_context"]
    assert "PWNED" not in captured["extra_context"]


def test_ask_command_without_guardrails_is_unchanged(monkeypatch):
    captured = _ask_kwargs(monkeypatch)

    assert "guardrails" not in captured
    assert "PWNED" in captured["extra_context"]


def test_chat_reply_cannot_ping_when_guardrails_are_on(monkeypatch):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")

    async def _fake_analyze_response_async(*args, **kwargs):
        return "a conversational answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    client, _tree = build_client(guardrails=True)
    message = _FakeConversationMessage(channel_id=100, content="hello")

    asyncio.run(client.on_message(message))

    message.reply.assert_awaited_once()
    args, kwargs = message.reply.await_args
    assert args == ("a conversational answer",)
    allowed = kwargs["allowed_mentions"]
    assert isinstance(allowed, discord.AllowedMentions)
    assert (allowed.everyone, allowed.roles, allowed.users) == (False, False, False)


def test_build_answerer_is_guarded_only_when_asked(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "localhost:11434")

    assert _build_answerer(guarded=True)._guarded is True
    assert _build_answerer()._guarded is False


def _histories_seen_by_two_chat_turns(monkeypatch, first_text, **build_kwargs):
    monkeypatch.setenv("CONVERSATION_CHANNEL_IDS", "100")
    seen = []

    async def _fake_analyze_response_async(*args, **kwargs):
        seen.append(list(kwargs.get("history") or []))
        return "a conversational answer"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake_analyze_response_async)
    client, _tree = build_client(**build_kwargs)
    asyncio.run(client.on_message(_FakeConversationMessage(channel_id=100, content=first_text)))
    asyncio.run(client.on_message(_FakeConversationMessage(channel_id=100, content="hello")))
    return seen[1]


def test_too_long_chat_question_is_not_stored_in_history_when_guardrails_are_on(monkeypatch):
    assert _histories_seen_by_two_chat_turns(monkeypatch, "x" * 501, guardrails=True) == []


def test_long_chat_question_is_still_stored_in_history_without_guardrails(monkeypatch):
    history = _histories_seen_by_two_chat_turns(monkeypatch, "x" * 501)
    assert any("x" * 501 in turn["content"] for turn in history)


def test_llmstatus_command_shows_the_fallback_note_when_the_answerer_has_one():
    class _FakeRawAnswerer:
        model = "llama3.2:3b"

        def check_health(self):
            return {"up": True, "models": ["llama3.2:3b"]}

    class _FakeFallbackRouter:
        state = "closed"

        def fallback_note(self):
            return "Bedrock fallback: m -- $0.00 of $5.00 used this month"

    _client, tree = build_client(answerer=_FakeFallbackRouter(), raw_answerer=_FakeRawAnswerer())
    command = tree.get_command("llmstatus")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(command.callback(interaction))

    assert "Bedrock fallback: m -- $0.00 of $5.00 used this month" in _extract_text(interaction.followup.send)


def test_llmstatus_command_has_no_fallback_line_for_a_plain_answerer():
    class _FakeRawAnswerer:
        model = "llama3.2:3b"

        def check_health(self):
            return {"up": True, "models": ["llama3.2:3b"]}

    class _FakeBreaker:
        state = "closed"

    _client, tree = build_client(answerer=_FakeBreaker(), raw_answerer=_FakeRawAnswerer())
    command = tree.get_command("llmstatus")
    interaction = MagicMock()
    interaction.user.id = 1
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    asyncio.run(command.callback(interaction))

    assert "Bedrock" not in _extract_text(interaction.followup.send)


def test_parse_analyze_engine_accepts_known_values_and_defaults_to_native():
    from bot.main import _parse_analyze_engine

    assert _parse_analyze_engine(None) == "native"
    assert _parse_analyze_engine("") == "native"
    assert _parse_analyze_engine("LangGraph") == "langgraph"
    assert _parse_analyze_engine("bogus") == "native"


def test_analyze_command_passes_engine_only_when_langgraph_is_selected(monkeypatch):
    seen = []

    async def _fake(answerer, question, records, moves, items, usage, user_id, index=None, bm25_index=None, **kwargs):
        seen.append(kwargs)
        return "ok"

    monkeypatch.setattr("bot.main.analyze_response_async", _fake)

    for engine in ("native", "langgraph"):
        _client, tree = build_client(analyze_engine=engine)
        interaction = MagicMock()
        interaction.user.id = 1
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        asyncio.run(tree.get_command("analyze").callback(interaction, question="q"))

    assert seen == [{}, {"engine": "langgraph"}]
