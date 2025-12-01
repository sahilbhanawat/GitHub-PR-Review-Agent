"""AST-based chunker using Tree-sitter to extract function definitions as discrete chunks."""

import os
from dataclasses import dataclass
from typing import List, Optional

try:
    import tree_sitter
    from tree_sitter import Parser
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


@dataclass
class FunctionChunk:
    """Represents a function definition extracted from source code."""

    name: str
    source_code: str
    start_line: int
    end_line: int
    file_path: str
    docstring: Optional[str] = None
    parameters: Optional[str] = None


class ASTChunker:
    """Extracts function definitions from Python files using Tree-sitter AST parsing."""

    def __init__(self, language: Optional[Language] = None):
        """
        Initialize the AST chunker.

        Args:
            language: Optional Tree-sitter Language instance for Python.
                      If None, will use tree-sitter-python to get Python language.
        """
        try:
            if language is None:
                self.language = tspython.language()
            else:
                self.language = language
            self.parser = Parser(self.language)
        except Exception as e:
            raise RuntimeError(f"Failed to initialize Tree-sitter Python parser: {e}") from e

    def parse_file(self, file_path: str, source_code: Optional[str] = None) -> List[FunctionChunk]:
        """
        Parse a Python file and extract all function definitions.

        Args:
            file_path: Path to the Python file.
            source_code: Optional source code content. If None, reads from file_path.

        Returns:
            List of FunctionChunk objects representing each function in the file.
        """
        if source_code is None:
            with open(file_path, "r", encoding="utf-8") as f:
                source_code = f.read()

        tree = self.parser.parse(bytes(source_code, "utf8"))
        chunks = []

        def traverse_node(node: tree_sitter.Node, chunks: List[FunctionChunk]) -> None:
            """Recursively traverse the AST to find function definitions."""
            if node.type == "function_definition":
                chunk = self._extract_function(node, source_code, file_path)
                if chunk:
                    chunks.append(chunk)

            for child in node.children:
                traverse_node(child, chunks)

        traverse_node(tree.root_node, chunks)
        return chunks

    def _extract_function(
        self, node: tree_sitter.Node, source_code: str, file_path: str
    ) -> Optional[FunctionChunk]:
        """
        Extract function information from a function_definition AST node.

        Args:
            node: The function_definition AST node.
            source_code: The full source code of the file.
            file_path: Path to the source file.

        Returns:
            FunctionChunk if successful, None otherwise.
        """
        try:
            # Extract function name
            name_node = None
            for child in node.children:
                if child.type == "identifier":
                    name_node = child
                    break

            if not name_node:
                return None

            function_name = source_code[name_node.start_byte : name_node.end_byte]

            # Extract parameters
            parameters = None
            for child in node.children:
                if child.type == "parameters":
                    parameters = source_code[child.start_byte : child.end_byte]
                    break

            # Extract docstring (first string literal in function body)
            docstring = None
            for child in node.children:
                if child.type == "block":
                    # Look for expression_statement with string
                    for stmt in child.children:
                        if stmt.type == "expression_statement":
                            for expr in stmt.children:
                                if expr.type == "string":
                                    docstring_raw = source_code[expr.start_byte : expr.end_byte]
                                    # Remove surrounding quotes
                                    docstring = docstring_raw.strip('"\'')
                                    break
                        if docstring:
                            break
                    break

            # Extract full function source code
            start_byte = node.start_byte
            end_byte = node.end_byte
            function_source = source_code[start_byte:end_byte]

            # Calculate line numbers (1-indexed)
            start_line = source_code[:start_byte].count("\n") + 1
            end_line = source_code[:end_byte].count("\n") + 1

            return FunctionChunk(
                name=function_name,
                source_code=function_source,
                start_line=start_line,
                end_line=end_line,
                file_path=file_path,
                docstring=docstring,
                parameters=parameters,
            )
        except Exception as e:
            # Log error but continue processing other functions
            print(f"Error extracting function from {file_path}: {e}")
            return None

    def parse_directory(self, directory_path: str, recursive: bool = True) -> List[FunctionChunk]:
        """
        Parse all Python files in a directory and extract function definitions.

        Args:
            directory_path: Path to the directory containing Python files.
            recursive: If True, recursively search subdirectories.

        Returns:
            List of FunctionChunk objects from all Python files in the directory.
        """
        all_chunks = []

        for root, dirs, files in os.walk(directory_path) if recursive else [(directory_path, [], os.listdir(directory_path))]:
            for file in files:
                if file.endswith(".py"):
                    file_path = os.path.join(root, file)
                    try:
                        chunks = self.parse_file(file_path)
                        all_chunks.extend(chunks)
                    except Exception as e:
                        print(f"Error parsing {file_path}: {e}")
                        continue

        return all_chunks

