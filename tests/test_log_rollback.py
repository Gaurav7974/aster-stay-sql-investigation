from app.services import common


def test_log_rollback_accepts_message_field(monkeypatch):
    seen = {}
    monkeypatch.setattr(common, "log_event", lambda event, **kw: seen.update(kw))
    common.log_rollback(
        "Payment initiation failed",
        message="Payment initiation rolled back (ValueError)",
        reservation_id=7,
    )
    assert seen["message"] == "Payment initiation rolled back (ValueError)"
    assert seen["reservation_id"] == 7
