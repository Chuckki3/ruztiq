from unittest.mock import MagicMock

from src.lambda_function import handler


def test_lambda_handler_passes_context_to_router(monkeypatch):
    router = MagicMock()
    router.handle.return_value = {"statusCode": 200}
    monkeypatch.setattr(handler, "router", router)
    event = {"body": "{}"}
    context = MagicMock()

    result = handler.lambda_handler(event, context)

    assert result == {"statusCode": 200}
    router.handle.assert_called_once_with(event, context=context)
