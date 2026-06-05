import ast
import unittest
from collections import defaultdict
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "greenflux"


def _module_name(path: Path) -> str:
    module = "greenflux." + str(path.relative_to(PACKAGE_ROOT).with_suffix("")).replace("/", ".")
    if module.endswith(".__init__"):
        module = module[:-9]
    return module


class ArchitectureTest(unittest.TestCase):
    def test_internal_import_graph_has_no_cycles(self):
        modules = {_module_name(path): path for path in PACKAGE_ROOT.rglob("*.py")}
        edges: dict[str, set[str]] = defaultdict(set)

        def owning_module(name: str) -> str | None:
            parts = name.split(".")
            for length in range(len(parts), 0, -1):
                candidate = ".".join(parts[:length])
                if candidate in modules:
                    return candidate
            return None

        for module, path in modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                target_name = None
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("greenflux"):
                    target_name = node.module
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("greenflux"):
                            target = owning_module(alias.name)
                            if target is not None and target != module:
                                edges[module].add(target)
                    continue
                if target_name is not None:
                    target = owning_module(target_name)
                    if target is not None and target != module:
                        edges[module].add(target)

        cycles = _strongly_connected_components(modules, edges)

        self.assertEqual([], cycles)

    def test_package_modules_do_not_use_star_imports(self):
        star_imports = []
        for path in PACKAGE_ROOT.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
                    star_imports.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")

        self.assertEqual([], star_imports)

    def test_internal_modules_import_canonical_modules_not_package_aggregators(self):
        modules = {_module_name(path): path for path in PACKAGE_ROOT.rglob("*.py")}
        package_modules = {module for module, path in modules.items() if path.name == "__init__.py"}
        imports = []

        def owning_module(name: str) -> str | None:
            parts = name.split(".")
            for length in range(len(parts), 0, -1):
                candidate = ".".join(parts[:length])
                if candidate in modules:
                    return candidate
            return None

        for module, path in modules.items():
            if module == "greenflux":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("greenflux"):
                    target = owning_module(node.module)
                    if target in package_modules and target != module:
                        imports.append(f"{module}:{node.lineno} -> {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if not alias.name.startswith("greenflux"):
                            continue
                        target = owning_module(alias.name)
                        if target in package_modules and target != module:
                            imports.append(f"{module}:{node.lineno} -> {alias.name}")

        self.assertEqual([], imports)


def _strongly_connected_components(
    modules: dict[str, Path],
    edges: dict[str, set[str]],
) -> list[list[str]]:
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    components: list[list[str]] = []

    def visit(module: str) -> None:
        indices[module] = lowlinks[module] = len(indices)
        stack.append(module)
        on_stack.add(module)
        for target in edges[module]:
            if target not in indices:
                visit(target)
                lowlinks[module] = min(lowlinks[module], lowlinks[target])
            elif target in on_stack:
                lowlinks[module] = min(lowlinks[module], indices[target])
        if lowlinks[module] != indices[module]:
            return
        component: list[str] = []
        while True:
            target = stack.pop()
            on_stack.remove(target)
            component.append(target)
            if target == module:
                break
        if len(component) > 1:
            components.append(sorted(component))

    for module in modules:
        if module not in indices:
            visit(module)
    return sorted(components)


if __name__ == "__main__":
    unittest.main()
