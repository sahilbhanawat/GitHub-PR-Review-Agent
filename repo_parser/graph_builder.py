"""Dependency graph builder based on import statements."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

try:
    from tree_sitter import Node, Parser
    try:
        import tree_sitter_python as tspython
    except ImportError:
        raise ImportError(
            "tree-sitter-python is required. Install with: pip install tree-sitter-python"
        )
except ImportError:
    raise ImportError(
        "tree-sitter is required. Install with: pip install tree-sitter"
    )

try:
    import git
except ImportError:
    git = None  # GitPython is optional


@dataclass
class ImportInfo:
    """Represents an import statement in a Python file."""

    module_name: str
    imported_items: List[str]
    import_type: str  # 'import', 'from_import', 'import_as'
    line_number: int
    file_path: str


class DependencyGraphBuilder:
    """Builds a dependency graph based on import statements in Python files."""

    def __init__(self, root_directory: str):
        """
        Initialize the dependency graph builder.

        Args:
            root_directory: Root directory of the Python project to analyze.
        """
        self.root_directory = Path(root_directory).resolve()
        self.language = tspython.language()
        self.parser = Parser(self.language)
        
        # Simple dictionary-based dependency structure
        # dependencies[file] = list of files it imports
        # dependents[file] = list of files that import it
        self.dependencies: Dict[str, List[str]] = {}
        self.dependents: Dict[str, List[str]] = {}
        self._file_imports: Dict[str, List[ImportInfo]] = {}
        
        # Optional GitPython repo reference
        self.git_repo = None
        if git is not None:
            try:
                self.git_repo = git.Repo(self.root_directory, search_parent_directories=True)
            except Exception:
                pass  # Not a git repo or GitPython unavailable

    def build_dependencies(self, recursive: bool = True) -> Dict[str, List[str]]:
        """
        Build the dependency relationships by analyzing all Python files in the directory.

        Args:
            recursive: If True, recursively search subdirectories.

        Returns:
            Dictionary mapping file paths to lists of files they depend on.
        """
        # First, collect all imports
        python_files = self._find_python_files(recursive)
        for file_path in python_files:
            try:
                imports = self._extract_imports(file_path)
                self._file_imports[str(file_path)] = imports
                self.dependencies[str(file_path)] = []
            except Exception as e:
                print(f"Error processing {file_path}: {e}")
                continue

        # Then, build dependency relationships based on imports
        for file_path, imports in self._file_imports.items():
            for import_info in imports:
                target_module = self._resolve_import(import_info.module_name, file_path)
                if target_module and target_module in self.dependencies:
                    # Add to dependencies
                    if target_module not in self.dependencies[file_path]:
                        self.dependencies[file_path].append(target_module)
                    
                    # Add to dependents
                    if target_module not in self.dependents:
                        self.dependents[target_module] = []
                    if file_path not in self.dependents[target_module]:
                        self.dependents[target_module].append(file_path)

        return self.dependencies

    def _find_python_files(self, recursive: bool = True) -> List[Path]:
        """Find all Python files in the root directory."""
        python_files = []
        if recursive:
            python_files = list(self.root_directory.rglob("*.py"))
        else:
            python_files = list(self.root_directory.glob("*.py"))

        # Filter out __pycache__ and virtual environments
        return [
            f
            for f in python_files
            if "__pycache__" not in str(f) and ".venv" not in str(f) and "venv" not in str(f)
        ]

    def _extract_imports(self, file_path: Path) -> List[ImportInfo]:
        """
        Extract import statements from a Python file using Tree-sitter.

        Args:
            file_path: Path to the Python file.

        Returns:
            List of ImportInfo objects.
        """
        with open(file_path, "r", encoding="utf-8") as f:
            source_code = f.read()

        tree = self.parser.parse(bytes(source_code, "utf8"))
        imports = []

        def traverse_node(node: Node) -> None:
            """Recursively traverse AST to find import statements."""
            if node.type == "import_statement":
                import_info = self._parse_import_statement(node, source_code, file_path)
                if import_info:
                    imports.append(import_info)
            elif node.type == "import_from_statement":
                import_info = self._parse_from_import(node, source_code, file_path)
                if import_info:
                    imports.append(import_info)

            for child in node.children:
                traverse_node(child)

        traverse_node(tree.root_node)
        return imports

    def _parse_import_statement(
        self, node: Node, source_code: str, file_path: Path
    ) -> Optional[ImportInfo]:
        """Parse a standard import statement: import module [as alias]"""
        try:
            # Find the module name and any aliases
            module_name = None
            imported_items = []

            for child in node.children:
                if child.type == "dotted_name" or child.type == "dotted_as_name":
                    if module_name is None:
                        # Extract the base module name
                        module_name = source_code[child.start_byte : child.end_byte]
                        # Handle "import module as alias"
                        if " as " in module_name:
                            parts = module_name.split(" as ")
                            module_name = parts[0].strip()
                            imported_items.append(parts[1].strip())
                        else:
                            imported_items.append(module_name.split(".")[-1])

            if not module_name:
                return None

            line_number = source_code[: node.start_byte].count("\n") + 1

            return ImportInfo(
                module_name=module_name,
                imported_items=imported_items,
                import_type="import",
                line_number=line_number,
                file_path=str(file_path),
            )
        except Exception as e:
            print(f"Error parsing import statement in {file_path}: {e}")
            return None

    def _parse_from_import(
        self, node: Node, source_code: str, file_path: Path
    ) -> Optional[ImportInfo]:
        """Parse a from-import statement: from module import item1, item2"""
        try:
            module_name = None
            imported_items = []

            # Find the module name (after 'from')
            found_from = False
            for child in node.children:
                if child.type == "from" or (found_from and (child.type == "dotted_name" or child.type == "relative_import")):
                    if not found_from and child.type == "from":
                        found_from = True
                        continue
                    if found_from and module_name is None:
                        module_name = source_code[child.start_byte : child.end_byte]
                        break

            # Find imported items (after 'import')
            found_import = False
            for child in node.children:
                if child.type == "import":
                    found_import = True
                    continue
                if found_import:
                    if child.type == "import_list":
                        # Parse individual items
                        for item in child.children:
                            if item.type == "dotted_name" or item.type == "aliased_import":
                                item_text = source_code[item.start_byte : item.end_byte]
                                if " as " in item_text:
                                    item_text = item_text.split(" as ")[0].strip()
                                imported_items.append(item_text)
                    elif child.type == "wildcard_import":
                        imported_items.append("*")

            if not module_name:
                return None

            if not imported_items:
                imported_items = ["*"]  # from module import *

            line_number = source_code[: node.start_byte].count("\n") + 1

            return ImportInfo(
                module_name=module_name,
                imported_items=imported_items,
                import_type="from_import",
                line_number=line_number,
                file_path=str(file_path),
            )
        except Exception as e:
            print(f"Error parsing from-import statement in {file_path}: {e}")
            return None

    def _resolve_import(self, module_name: str, importing_file: str) -> Optional[str]:
        """
        Resolve an import module name to an actual file path.

        Args:
            module_name: The module name from the import statement.
            importing_file: The file path that contains the import.

        Returns:
            Resolved file path if found, None otherwise.
        """
        importing_path = Path(importing_file)

        # Handle relative imports
        if module_name.startswith("."):
            # Relative import - resolve relative to importing file's directory
            parts = module_name.split(".")
            levels = len([p for p in parts if p == ""])
            base_dir = importing_path.parent

            for _ in range(levels - 1):
                base_dir = base_dir.parent

            if levels < len(parts):
                module_name = ".".join([p for p in parts if p])
            else:
                module_name = importing_path.stem

            # Try to find __init__.py or .py file
            target_path = base_dir / module_name.replace(".", "/")
            if (target_path / "__init__.py").exists():
                return str(target_path / "__init__.py")
            if target_path.with_suffix(".py").exists():
                return str(target_path.with_suffix(".py"))

        # Handle absolute imports
        # First, try to find within the project root
        module_parts = module_name.split(".")
        possible_paths = [
            self.root_directory / Path(*module_parts).with_suffix(".py"),
            self.root_directory / Path(*module_parts) / "__init__.py",
        ]

        for path in possible_paths:
            if path.exists():
                return str(path)

        # Try relative to importing file's directory
        importing_dir = importing_path.parent
        possible_paths = [
            importing_dir / Path(*module_parts).with_suffix(".py"),
            importing_dir / Path(*module_parts) / "__init__.py",
        ]

        for path in possible_paths:
            if path.exists():
                return str(path)

        # If not found, it might be an external package
        # Return None to indicate external dependency (not tracked)
        return None

    def get_dependencies(self, file_path: str) -> List[str]:
        """
        Get all files that the given file depends on (imports).

        Args:
            file_path: Path to the file.

        Returns:
            List of file paths that are dependencies.
        """
        file_path_str = str(Path(file_path).resolve())
        return self.dependencies.get(file_path_str, [])

    def get_dependents(self, file_path: str) -> List[str]:
        """
        Get all files that depend on (import) the given file.

        Args:
            file_path: Path to the file.

        Returns:
            List of file paths that depend on this file.
        """
        file_path_str = str(Path(file_path).resolve())
        return self.dependents.get(file_path_str, [])

    def get_import_info(self, file_path: str) -> List[ImportInfo]:
        """
        Get all import information for a specific file.

        Args:
            file_path: Path to the file.

        Returns:
            List of ImportInfo objects.
        """
        file_path_str = str(Path(file_path).resolve())
        return self._file_imports.get(file_path_str, [])
