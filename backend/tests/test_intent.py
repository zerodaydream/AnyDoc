"""Intent routing: what the router sees, and how its output is turned into a safe decision."""

from backend.answering.intent import IntentOut, _intent, intent_prompt


def test_router_sees_only_the_users_own_messages() -> None:
    history = [("user", "What was Q3 revenue?"), ("assistant", "Revenue was 4.2 M EUR [quote from the file]")]
    prompt = intent_prompt("and Q4?", history, "report", "a PDF document, 15 pages")
    assert "What was Q3 revenue?" in prompt and "4.2 M" not in prompt  # earlier answers hold document text
    assert "<latest_message>\nand Q4?\n</latest_message>" in prompt and "a PDF document, 15 pages" in prompt


def test_small_talk_reply_is_kept_short_and_never_carries_numbers() -> None:
    ok = _intent(IntentOut(intent="small_talk", reply="Hi!  Ask me about the report."), "hi", "report", False)
    assert (ok.kind, ok.reply) == ("small_talk", "Hi! Ask me about the report.")
    numeric = _intent(IntentOut(intent="small_talk", reply="You're welcome, the total was 302."), "thx", "report", True)
    assert "302" not in numeric.reply and '"report"' in numeric.reply
    empty = _intent(IntentOut(intent="small_talk"), "hey", "", False)
    assert "this document" in empty.reply
    assert len(_intent(IntentOut(intent="small_talk", reply="a " * 400), "hi", "r", False).reply) <= 400


def test_follow_up_needs_history_and_a_restatement() -> None:
    out = IntentOut(intent="follow_up", standalone_question="  Q4   revenue? ")
    assert _intent(out, "and Q4?", "r", True).search_question == "Q4 revenue?"
    assert _intent(out, "and Q4?", "r", False).kind == "document_question"  # nothing earlier to depend on
    blank = _intent(IntentOut(intent="follow_up"), "and Q4?", "r", True)
    assert (blank.kind, blank.search_question) == ("document_question", "and Q4?")
