#!/usr/bin/env python3
"""Warn instead of aborting when Jetson unified memory grows during profiling."""
import ast
import re
from pathlib import Path
from textwrap import indent


WARNING = "Memory profiling: free memory grew from %s GiB to %s GiB during profiling (Jetson UMA host noise); continuing."


def patch_worker(src: str) -> str:
    # The ROCm fallback changed both the indentation and the initial-memory
    # expression. Match the assertion itself, not the wording of its message.
    matches = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        match = re.fullmatch(
            r"(init_free_memory|self\.init_snapshot\.free_memory) >=? free_gpu_memory",
            ast.unparse(node.test),
        )
        if match:
            matches.append((node, match[1]))

    if not matches and any(
        isinstance(node, ast.Constant) and node.value == WARNING
        for node in ast.walk(tree)
    ):
        return src
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected one vLLM memory-profiling assertion, found {len(matches)}. "
            "Inspect determine_available_memory() before updating the patch."
        )

    node, initial = matches[0]
    lines = src.splitlines(keepends=True)
    prefix = lines[node.lineno - 1][:node.col_offset]
    if prefix.strip() or node.end_lineno is None or node.end_col_offset is None:
        raise RuntimeError("Expected a standalone memory-profiling assertion")
    # AST offsets count UTF-8 bytes. Preserve trailing comments and newlines.
    suffix = lines[node.end_lineno - 1].encode()[node.end_col_offset:].decode()
    replacement = f'''if {initial} < free_gpu_memory:
    logger.warning(
        "{WARNING}",
        format_gib({initial}),
        format_gib(free_gpu_memory),
    )'''
    lines[node.lineno - 1:node.end_lineno] = [indent(replacement, prefix) + suffix]
    result = ''.join(lines)
    ast.parse(result, filename='gpu_worker.py')
    return result


def main():
    import vllm

    if not vllm.__file__:
        raise RuntimeError("Cannot locate installed vLLM")
    path = Path(vllm.__file__).parent / 'v1/worker/gpu_worker.py'
    print(f"Checking memory profiling in {path} (vLLM {getattr(vllm, '__version__', 'unknown')})")
    try:
        src = path.read_text()
        patched = patch_worker(src)
        if patched != src:
            path.write_text(patched)
            print("patched memory-profiling assert -> warning")
        else:
            print("memory-profiling warning already installed")
    except OSError as exc:
        raise RuntimeError(f"Cannot patch {path}: {exc}") from exc


if __name__ == '__main__':
    main()
