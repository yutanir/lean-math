"""Resolve locally installed library modules for read-only Lean theorem inspection."""
import os
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(os.environ.get("PLUGIN_DATA") or Path.home() / ".lean-math").resolve()
PROJECT = DATA / "project"
LEAN = "lean"


def lean_identifier(value):
    parts = value.split(".")
    return len(value) <= 250 and all(
        part and part[0].isalpha() and all(c.isalnum() or c in "_'" for c in part)
        for part in parts
    )


def module_environment(library, module):
    if not lean_identifier(module):
        raise ValueError("Expected a fully qualified Lean module name")
    version = "4.36.0"
    if library != "mathlib" or module.split(".")[0] != "Mathlib":
        raise ValueError("Expected a Mathlib module")
    root = PROJECT
    dirs = [root / ".lake/build/lib/lean"]
    dirs.extend(p / ".lake/build/lib/lean" for p in (root / ".lake/packages").glob("*") if p.is_dir())
    artifact = Path(*module.split(".")).with_suffix(".olean")
    if not any((d / artifact).is_file() for d in dirs):
        raise ValueError(f"Module {module} is not built for {library} at Lean {version}")
    paths = os.pathsep.join(str(d.relative_to(root)) for d in sorted(dirs, key=lambda p: "mathlib" not in p.parts))
    return LEAN, root, paths


def declaration_input(library, module, declaration, definition=False):
    if not lean_identifier(declaration):
        raise ValueError("Expected a fully qualified Lean declaration name")
    lean, root, paths = module_environment(library, module)
    kind = "defnInfo" if definition else "thmInfo"
    show = f"#print {declaration}" if definition else f"#check @{declaration}"
    src = (f"import Lean.Elab.Command\nimport {module}\n"
           f'run_cmd match (← Lean.getEnv).find? "{declaration}".toName with\n'
           f'  | some (.{kind} _) => pure ()\n'
           '  | _ => throwError "Declaration kind does not match the request"\n'
           f"{show}\n#print axioms {declaration}\n")
    return lean, root, paths, src


@lru_cache(maxsize=1)
def declaration_index():
    root = PROJECT / ".lake/packages/mathlib"
    pattern = re.compile(r"^\s*(?:(?:protected|noncomputable|public|private)\s+)*(?:lemma|theorem|def|abbrev|structure|class|inductive)\s+([\w.']+)", re.MULTILINE)
    entries = []
    for source in (root / "Mathlib").rglob("*.lean"):
        relative = source.relative_to(root)
        if not (root / ".lake/build/lib/lean" / relative.with_suffix(".olean")).is_file():
            continue
        module = ".".join(relative.with_suffix("").parts)
        for match in pattern.finditer(source.read_text(encoding="utf-8", errors="replace")):
            entries.append(("mathlib", module, match[1], match[1].casefold(), module.casefold()))
    return entries


def find_modules(query):
    terms = re.findall(r"[\w']+", query.casefold())
    if not terms or len(terms) > 8 or len(query) > 160:
        raise ValueError("Search with up to eight English Lean keywords or a declaration name")
    results = []
    for library, module, name, key, module_key in declaration_index():
        if all(term in key or term in module_key for term in terms):
            rank = sum(4 if term == key else 2 if term in key else 0 for term in terms)
            results.append((-rank, module, name, library))
    return [{"library": library, "module": module, "source_name": name}
            for _, module, name, library in sorted(results)[:16]]
