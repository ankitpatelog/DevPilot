from backend.repository.parser import parse_source
from backend.repository.symbol_extractor import Symbol, extract_symbols


def test_extracts_payment_service_symbols():
    source = (
        "class PaymentService:\n"
        "    def process_payment(self):\n"
        "        pass\n"
        "\n"
        "    def refund_payment(self):\n"
        "        pass\n"
    )

    parsed = parse_source("backend/services/payment.py", source)
    symbols = extract_symbols(parsed)

    assert len(symbols) == 3

    assert symbols[0] == Symbol(
        file_path="backend/services/payment.py",
        language="python",
        name="PaymentService",
        qualified_name="PaymentService",
        symbol_type="class",
        line=1,
        end_line=6,
    )

    assert symbols[1].name == "process_payment"
    assert symbols[1].qualified_name == "PaymentService.process_payment"
    assert symbols[1].symbol_type == "method"
    assert symbols[1].class_name == "PaymentService"
    assert symbols[1].line == 2

    assert symbols[2].name == "refund_payment"
    assert symbols[2].symbol_type == "method"
    assert symbols[2].line == 5


def test_extracts_async_function():
    source = (
        "async def create_order():\n"
        "    return True\n"
    )

    symbols = extract_symbols(parse_source("orders.py", source))

    assert len(symbols) == 1
    assert symbols[0].name == "create_order"
    assert symbols[0].symbol_type == "function"
    assert symbols[0].is_async is True


def test_preserves_nested_qualified_name():
    source = (
        "class Service:\n"
        "    def run(self):\n"
        "        def helper():\n"
        "            pass\n"
    )

    symbols = extract_symbols(parse_source("service.py", source))

    helper = next(symbol for symbol in symbols if symbol.name == "helper")

    assert helper.qualified_name == "Service.run.helper"
    assert helper.symbol_type == "function"


def test_returns_symbols_in_source_order():
    source = (
        "def first():\n"
        "    pass\n"
        "\n"
        "class Second:\n"
        "    pass\n"
    )

    symbols = extract_symbols(parse_source("example.py", source))

    assert [symbol.name for symbol in symbols] == ["first", "Second"]


def test_parse_error_returns_no_symbols():
    parsed = parse_source("broken.py", "def broken(:\n")

    assert parsed["status"] == "error"
    assert extract_symbols(parsed) == []


def test_unsupported_file_returns_no_symbols():
    parsed = parse_source("README.md", "# Example")

    assert extract_symbols(parsed) == []


def test_partial_parse_can_produce_symbols():
    parsed = {
        "file": "example.js",
        "language": "javascript",
        "status": "partial",
        "classes": [],
        "functions": [
            {
                "name": "work",
                "qualified_name": "work",
                "line": 1,
                "end_line": 2,
                "is_async": None,
            }
        ],
        "methods": [],
        "errors": [{"message": "Syntax error", "line": 3}],
    }

    symbols = extract_symbols(parsed)

    assert len(symbols) == 1
    assert symbols[0].name == "work"
    assert symbols[0].is_async is None


def test_invalid_definition_is_skipped():
    parsed = {
        "file": "example.py",
        "language": "python",
        "status": "ok",
        "classes": [],
        "functions": [
            {
                "name": "invalid",
                "qualified_name": "invalid",
                "line": 5,
                "end_line": 2,
            }
        ],
        "methods": [],
    }

    assert extract_symbols(parsed) == []