from backend.repository.parser import parse_source


def test_python_payment_service():
    source = (
        "class PaymentService:\n"
        "    def process_payment(self):\n"
        "        pass\n"
        "\n"
        "    def refund_payment(self):\n"
        "        pass\n"
    )

    result = parse_source("backend/services/payment.py", source)

    assert result["status"] == "ok"
    assert result["language"] == "python"

    assert [item["name"] for item in result["classes"]] == [
        "PaymentService"
    ]

    assert result["functions"] == []

    assert [item["name"] for item in result["methods"]] == [
        "process_payment",
        "refund_payment",
    ]

    assert result["methods"][0]["qualified_name"] == (
        "PaymentService.process_payment"
    )
    assert result["methods"][0]["line"] == 2


def test_python_imports_functions_and_calls():
    source = (
        "import os\n"
        "from .payments import charge as make_charge\n"
        "\n"
        "async def create_order():\n"
        "    make_charge()\n"
        "    os.getcwd()\n"
    )

    result = parse_source("orders.py", source)

    assert result["status"] == "ok"
    assert result["functions"][0]["name"] == "create_order"
    assert result["functions"][0]["is_async"] is True

    assert result["imports"] == [
        {
            "module": "os",
            "name": None,
            "alias": None,
            "level": 0,
            "line": 1,
        },
        {
            "module": "payments",
            "name": "charge",
            "alias": "make_charge",
            "level": 1,
            "line": 2,
        },
    ]

    assert [item["name"] for item in result["calls"]] == [
        "make_charge",
        "os.getcwd",
    ]


def test_nested_python_function_is_not_a_method():
    source = (
        "class Service:\n"
        "    def run(self):\n"
        "        def helper():\n"
        "            pass\n"
        "        helper()\n"
    )

    result = parse_source("service.py", source)

    assert [item["name"] for item in result["methods"]] == ["run"]
    assert [item["name"] for item in result["functions"]] == ["helper"]
    assert result["functions"][0]["qualified_name"] == "Service.run.helper"


def test_python_syntax_error_is_reported():
    result = parse_source("broken.py", "def broken(:\n")

    assert result["status"] == "error"
    assert result["errors"]
    assert result["errors"][0]["line"] == 1


def test_javascript_symbols_imports_and_calls():
    source = (
        'import gateway from "./gateway";\n'
        "\n"
        "class PaymentService {\n"
        "  processPayment() {\n"
        "    gateway.charge();\n"
        "  }\n"
        "}\n"
        "\n"
        "function createOrder() {\n"
        "  return gateway.charge();\n"
        "}\n"
    )

    result = parse_source("payment.js", source)

    assert result["status"] == "ok", result["errors"]

    assert [item["name"] for item in result["classes"]] == [
        "PaymentService"
    ]

    assert [item["name"] for item in result["methods"]] == [
        "processPayment"
    ]

    assert [item["name"] for item in result["functions"]] == [
        "createOrder"
    ]

    assert result["imports"][0]["module"] == "./gateway"

    assert [item["name"] for item in result["calls"]] == [
        "gateway.charge",
        "gateway.charge",
    ]


def test_typescript_function():
    source = (
        "function greet(name: string): string {\n"
        "  return name;\n"
        "}\n"
    )

    result = parse_source("greet.ts", source)

    assert result["status"] == "ok", result["errors"]
    assert result["functions"][0]["name"] == "greet"


def test_unsupported_extension():
    result = parse_source("README.md", "# Example")

    assert result["status"] == "unsupported"
    assert result["classes"] == []
    assert result["errors"]