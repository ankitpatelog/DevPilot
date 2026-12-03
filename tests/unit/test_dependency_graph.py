from backend.repository.dependency_graph import build_dependency_graph
from backend.repository.parser import parse_source


def test_python_direct_and_indirect_dependencies():
    parsed_files = [
        parse_source(
            "backend/routes/order.py",
            "from backend.services import payment\n",
        ),
        parse_source(
            "backend/services/payment.py",
            "from backend.services import gateway\n",
        ),
        parse_source(
            "backend/services/gateway.py",
            "def charge():\n    pass\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("backend/routes/order.py") == [
        "backend/services/payment.py"
    ]

    assert dependencies.importers_of("backend/services/payment.py") == [
        "backend/routes/order.py"
    ]

    assert dependencies.affected_files("backend/services/gateway.py") == [
        "backend/routes/order.py",
        "backend/services/payment.py",
    ]


def test_python_relative_import():
    parsed_files = [
        parse_source(
            "backend/services/order.py",
            "from . import payment\n",
        ),
        parse_source(
            "backend/services/payment.py",
            "def charge():\n    pass\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("backend/services/order.py") == [
        "backend/services/payment.py"
    ]


def test_python_import_from_package_init():
    parsed_files = [
        parse_source(
            "main.py",
            "from backend.services import helper\n",
        ),
        parse_source(
            "backend/services/__init__.py",
            "def helper():\n    pass\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("main.py") == [
        "backend/services/__init__.py"
    ]


def test_javascript_relative_import():
    parsed_files = [
        parse_source(
            "src/order.js",
            'import payment from "./payment";\n',
        ),
        parse_source(
            "src/payment.js",
            "function charge() {}\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("src/order.js") == [
        "src/payment.js"
    ]


def test_typescript_directory_index_import():
    parsed_files = [
        parse_source(
            "src/order.ts",
            'import service from "./services";\n',
        ),
        parse_source(
            "src/services/index.ts",
            "function service(): void {}\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("src/order.ts") == [
        "src/services/index.ts"
    ]


def test_external_import_is_reported_as_unresolved():
    parsed_files = [
        parse_source(
            "main.py",
            "import requests\n",
        ),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.dependencies_of("main.py") == []
    assert dependencies.unresolved_imports == [
        {
            "file": "main.py",
            "module": "requests",
            "name": None,
            "line": 1,
        }
    ]


def test_unknown_file_queries_return_empty_lists():
    dependencies = build_dependency_graph([])

    assert dependencies.dependencies_of("missing.py") == []
    assert dependencies.importers_of("missing.py") == []
    assert dependencies.affected_files("missing.py") == []


def test_files_with_parse_errors_are_not_added():
    parsed_files = [
        parse_source("broken.py", "def broken(:\n"),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert "broken.py" not in dependencies.graph


def test_cycles_do_not_include_changed_file_in_affected_results():
    parsed_files = [
        parse_source("a.py", "import b\n"),
        parse_source("b.py", "import a\n"),
    ]

    dependencies = build_dependency_graph(parsed_files)

    assert dependencies.affected_files("a.py") == ["b.py"]