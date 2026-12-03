"""Lean MCP entry point for the dedicated math project."""
import asyncio
import time
from threading import Event
import json
from collections import OrderedDict
import tempfile
import shutil
import secrets
import IsolatedLean
import os
import re
import subprocess
from pathlib import Path

from LibraryCheck import DATA, PROJECT, declaration_input, lean_identifier, module_environment, find_modules
from mcp.types import ToolAnnotations
from lean_lsp_mcp import config
from lean_lsp_mcp.instructions import INSTRUCTIONS
from lean_lsp_mcp.server import create_server

ROOT = Path(__file__).resolve().parent
PAPERS = DATA / "sources"
SLOTS = asyncio.Semaphore(2)
VERIFICATION_RESPONSE_WAIT_SECONDS = 45
ISOLATED_SLOT = asyncio.Semaphore(1)  # Keep Docker resource usage bounded.
GUIDANCE = """
Pending phases queued, running, saving and cancelling include elapsed_seconds.
If the user requests cancellation, call lean_cancel_verification for that job ID
and poll until cancelled or finished. If verification returns status=pending, call lean_verification_result with the same job_id until complete.
Before writing a mathematical explanation, read the bundled AGENTS.md
through the skill or lean_explanation_guides. Use the reader's stated background
and otherwise infer prerequisites from the question.
Use lean_find_modules with short English mathematical or Lean keywords and
prefer specific Mathlib modules.
When asked to save definitions, lemmas or theorems from any mathematical text,
use lean_save_paper with the title and relevant source locator in citation.
Report persistence only when the verification and save have succeeded.
If pending, poll lean_verification_result. Use lean_search_papers and
lean_read_paper to find saved results and pass their IDs in papers to reuse them.
For proof explanations, first look for a library theorem with the same
hypotheses and conclusion, including equivalent formulations. Unless the user
requests a new proof or a particular method, read the matching declaration's
proof body with lean_declaration_file and consult helper declarations as needed.
Explain the actual proof in natural language, following its main steps and
naming the library theorem. A checked type or dependency report alone does not
establish the proof's argument. If the proof body cannot be retrieved, report
that limitation and label any independently reconstructed argument.
For unmatched claims, requested new proofs, or requested proof methods,
make the argument intended for the answer the first verification job.
Respect the requested method and allowed prerequisites. First formalize the
outer argument that connects the main intermediate claims to the requested
conclusion. Submit this connected theorem with lean_check_declarations before
working on individual subproofs. Use applicable proved library lemmas directly.
Where an intermediate result still needs proof, give its precise statement as
an explicit hypothesis and report the first verification as conditional.
Keep the main inferential steps in the theorem: do not assume the conclusion
or a premise that already packages the reasoning the user wants checked.
After the outer argument passes, prove or discharge those premises and recheck
the combined theorem. Use lean_explain_check for a small complete argument.

Poll a pending job with its job_id before writing the answer. While it is
pending, do not start a separate check of an easier inequality or of the same
conclusion by another method. On failure, use diagnostics to repair and
resubmit the intended argument. Report any remaining gap without filling it
with an unverified proof in the answer.

For a named definition, call lean_explain_check with definition=true and its
declaration to obtain the checked definition. For a new definition, supply
statement and definition_body. Repair errors using diagnostics. Do not weaken
the claim silently or assume the step the user asked you to establish.

For research-level material whose foundations are missing from the libraries,
abstract the needed objects, constructions, and cited results as explicit
parameters and hypotheses of the Lean theorem. Retain the relationships
needed for the argument, and check the downstream implications. Do not add
global axioms, use sorry, or take the target conclusion as a hypothesis.
Prefer the smallest faithful conditional claim. Name each external premise
and its source when known. In the answer state that the argument is checked
conditional on those premises, identify any mathematical content abstracted
away, and distinguish explicit hypotheses from Lean's reported axiom dependencies.
For a newly formalized proof, present the full proof only after the connected
final theorem and its required steps return verified=true. Follow the returned
Lean source in order and tie every major inference to a checked declaration
or a cited library lemma. Show the checked statement and axiom dependencies.
If verification remains partial after retries, describe the verified steps and
the specific blocker. Do not supply the missing argument as a completed proof.
"""
# Keep the upstream project fixed. The wire transport is selected in main.
os.environ[config.ACTIVE_TRANSPORT_ENV] = "streamable-http"
os.environ[config.PROJECT_PATH_ENV] = str(PROJECT)
os.environ[config.INSTRUCTIONS_ENV] = INSTRUCTIONS + "\n" + GUIDANCE
os.environ[config.DISABLED_TOOLS_ENV] = ",".join((
    "lean_run_code", "lean_multi_attempt", "lean_build", "lean_minimal_hypotheses",
    "lean_profile_proof", "lean_local_search", "lean_leansearch", "lean_loogle",
    "lean_leanfinder", "lean_hammer_premise", "lean_code_actions",
    "lean_get_widgets", "lean_get_widget_source",
))
server = create_server()

# Each field is limited to a single expression or tactic line. Rebuild it from
# accepted tokens, so two adjacent tokens cannot introduce comments or commands.
TOKEN = re.compile(r"[^\W\d_][\w']*(?:\.[^\W\d_][\w']*)*|[0-9]+|<->|->|=>|<=|>=|[∀∃→↔∧∨¬≤≥≠ℕℤℂℝ‖∈↦⟶≫𝟙⥤×∣+*/%^=<>(),:|·\[\]-]")
TERMS = set("Nat Int Bool Prop True False And Or Not Iff Fin List Option Nat.succ Nat.add Nat.mul Nat.pow Nat.ModEq Int.natAbs List.length List.reverse List.append true false".split())
TACTICS = set("intro intros exact apply constructor left right cases induction with zero succ ih rfl assumption trivial omega simp simpa only at rw decide contradiction exfalso have show from congrArg And.intro Or.inl Or.inr Nat.zero_add Nat.add_zero Nat.add_comm Nat.add_assoc Nat.mul_comm Nat.mul_assoc Nat.mul_add Nat.add_mul".split())

# Fixed imports and declarations. Symbolic input cannot select files or execute IO.
ANALYSIS_TERMS = set("""
    ℂ ℝ ‖ norm Complex Real AnalyticOnNhd Differentiable DifferentiableAt Continuous
    ContinuousOn Set.range Set.Icc Metric.ball Metric.closedBall Metric.sphere
    Bornology.IsBounded Complex.I Complex.re Complex.im deriv
""".split())
ANALYSIS_LEMMAS = set("""
    AnalyticOnNhd.add
    norm_add_le norm_mul norm_nonneg norm_neg norm_zero norm_pos_iff
    mul_le_mul_of_nonneg_right le_trans lt_of_le_of_lt lt_irrefl
    abs_of_nonneg Complex.norm_real Real.norm_eq_abs
""".split())

# Select only modules needed by the submitted vocabulary.
SUBJECTS = [
    ("Mathlib.Tactic.Ring", "", "Type Group Monoid Ring CommRing Semiring CommSemiring Field",
     "ring mul_assoc mul_comm mul_left_cancel add_assoc add_comm add_mul mul_add pow_two"),
    ("Mathlib.CategoryTheory.Functor.Basic", "CategoryTheory",
     "Type Category ⟶ ≫ 𝟙 ⥤ CategoryTheory.Functor CategoryTheory.Category",
     "Category.assoc Category.comp_id Category.id_comp"),
    ("Mathlib.Geometry.Euclidean.Angle.Unoriented.RightAngle", "EuclideanGeometry",
     "dist EuclideanGeometry.angle Real.pi", "dist_comm dist_triangle"),
    ("Mathlib.Analysis.InnerProductSpace.PiL2", "", "EuclideanSpace", ""),
]
SUBJECT_TERMS = {w for _, _, terms, _ in SUBJECTS for w in terms.split()}
SUBJECT_LEMMAS = {w for _, _, _, lemmas in SUBJECTS for w in lemmas.split()}
LIB_DIRS = [PROJECT / ".lake/build/lib/lean"] + [
    package / ".lake/build/lib/lean"
    for package in sorted((PROJECT / ".lake/packages").glob("*"), key=lambda p: p.name != "mathlib") if package.is_dir()
]


ISOLATED_TOKEN = re.compile(r":=|\.\.|[∫∑∏∪∩⊆∘←⟨⟩{}_⁻¹∞]" + "|" + TOKEN.pattern)


def checked_line(line, words, constants, *, locals_=None):
    lexer = TOKEN if locals_ is None else ISOLATED_TOKEN
    if not line.strip() or len(line) > 800:
        raise ValueError("Expected one nonempty line of at most 800 characters")
    tokens = []
    for match in re.finditer(r"\S+", line):
        part = match.group()
        pos = 0
        while pos < len(part):
            token_match = lexer.match(part, pos)
            if not token_match:
                raise ValueError("Unsupported character in formula or proof")
            token = token_match.group()
            if locals_ is not None and token in locals_:
                token = "«" + token + "»"
            elif token in constants:
                token = "_root_." + ".".join("«" + part + "»" for part in token.split("."))
            elif token[0].isalpha():
                if token not in words and not re.fullmatch(r"[^\W\d_][0-9]?", token):
                    raise ValueError(f"Unsupported identifier: {token}")
            if token.isdecimal() and len(token) > 8:
                raise ValueError("Numeral too large")
            tokens.append(token)
            pos = token_match.end()
    # Spaces around the closing norm delimiter are ambiguous to Lean; render norm explicitly.
    norm_open = False
    for i, token in enumerate(tokens):
        if token == "‖":
            tokens[i] = "))" if norm_open else "(norm ("
            norm_open = not norm_open
    if norm_open:
        raise ValueError("Unpaired norm delimiter")
    rendered = " ".join(tokens)
    return rendered.replace(" .. ", "..") if locals_ is not None else rendered


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_explanation_guides() -> dict:
    """Read the bundled mathematical writing guide before drafting the explanation."""
    guide = ROOT / "skills/lean-math/references/AGENTS.md"
    return {"AGENTS.md": guide.read_text(encoding="utf-8-sig")}


# Random handles are capabilities. Results expire even if the caller disconnects.
VERIFICATION_JOBS = {}
PAPER_JOBS = {}
JOB_PROGRESS = {}


async def job_response(job_id, seconds):
    task = VERIFICATION_JOBS.get(job_id)
    if task is None:
        return {"verified": False, "diagnostic": "Unknown or expired verification job"}
    done, _ = await asyncio.wait({task}, timeout=seconds)
    progress = JOB_PROGRESS[job_id]
    elapsed = round((progress.get("finished") or time.monotonic()) - progress["started"], 1)
    if done:
        return {**task.result(), "elapsed_seconds": elapsed}
    return {"status": "pending", "phase": progress["phase"], "elapsed_seconds": elapsed,
            "job_id": job_id, "next_tool": "lean_verification_result"}


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_verification_result(job_id: str = "", paper_id: str = "") -> dict:
    """Get verification results. For source saves, use paper_id after an interruption."""
    if paper_id:
        try:
            target = paper_path(paper_id)
            if target.exists():
                return read_paper(paper_id)
        except (OSError, ValueError) as err:
            return {"verified": False, "diagnostic": str(err)}
        job_id = PAPER_JOBS.get(paper_id, "")
    return await job_response(job_id, VERIFICATION_RESPONSE_WAIT_SECONDS)


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False))
async def lean_cancel_verification(job_id: str = "", paper_id: str = "") -> dict:
    """Cancel one verification by job_id or paper_id. Poll until cancelled."""
    job_id = job_id or PAPER_JOBS.get(paper_id, "")
    task = VERIFICATION_JOBS.get(job_id)
    if task is None or task.done():
        return await job_response(job_id, 0)
    progress = JOB_PROGRESS[job_id]
    if progress["phase"] == "saving":
        return {**await job_response(job_id, 0),
                "diagnostic": "Atomic save already started; wait for its result"}
    progress["cancel"].set()
    if progress["phase"] == "queued":
        progress["wake"].set()
    progress["phase"] = "cancelling"
    return await job_response(job_id, 0)


def paper_path(paper_id):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", paper_id):
        raise ValueError("Use a paper_id of up to 64 letters, digits, hyphens or underscores")
    return PAPERS / paper_id


def read_paper(paper_id):
    return json.loads((paper_path(paper_id) / "record.json").read_text(encoding="utf-8"))


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_search_papers(query: str) -> dict:
    """Search saved mathematical text titles, citations, declaration names and statements."""
    if len(query) > 200:
        return {"diagnostic": "Search is limited to 200 characters"}
    matches = []
    for path in sorted(PAPERS.glob("*/record.json")):
        if path.parent.name.startswith("."):
            continue
        record = read_paper(path.parent.name)
        searchable = " ".join((record["paper_id"], record["citation"], json.dumps(
            record["statements"], ensure_ascii=False))).casefold()
        if all(term in searchable for term in query.casefold().split()):
            matches.append({key: record[key] for key in
                            ("paper_id", "citation", "library", "statements")})
            if len(matches) == 20:
                break
    return {"papers": matches}


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_read_paper(paper_id: str) -> dict:
    """Read a saved source's checked source, statements, citation and axiom dependencies."""
    try:
        return read_paper(paper_id)
    except (OSError, ValueError) as err:
        return {"diagnostic": str(err)}


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
async def lean_save_paper(paper_id: str, citation: str, declarations: list[dict],
                          modules: list[str], library: str = "mathlib",
                          constants: list[str] | None = None,
                          papers: list[str] | None = None) -> dict:
    """Verify declarations from a mathematical text in isolation and save on success.
    In citation, give the title and available chapter, page, or theorem label. Use the declaration format of lean_check_declarations.
    Represent unformalized premises as explicit theorem hypotheses. Use only
    when the user requests persistence. If pending, poll lean_verification_result. If transport
    disconnects, use lean_verification_result with the same paper_id.
    For revisions choose a new paper_id.
    """
    try:
        target = paper_path(paper_id)
        if target.exists() or not citation.strip() or len(citation) > 2000:
            raise ValueError("Provide a new paper_id and a citation of 1–2000 characters")
    except ValueError as err:
        return {"verified": False, "diagnostic": str(err)}
    return await start_verification(
        declarations, modules, library, constants, papers, (target, citation))


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_check_declarations(declarations: list[dict], modules: list[str],
                                  library: str = "mathlib", constants: list[str] | None = None,
                                  papers: list[str] | None = None) -> dict:
    """Check an ordered Lean development in a network-disabled container.
    Select modules with lean_find_modules. To reuse saved declarations supply
    their paper IDs in papers and use their names in the new proof.
    Each declaration has kind (def or
    theorem), name, type (multi-line string), and either body (def term) or
    proof_lines (theorem tactics). Later declarations can use earlier names.
    Each declaration may list local_names (multi-letter binder and hypothesis names).
    Use calc, have, rw, rcases, refine, ring, linarith and integral notation ∫ x in a..b, f x.
    Import the modules providing any notation or tactic you use.
    If status=pending, poll lean_verification_result(job_id) until complete.
    Return the exact checked code and dependencies of every declaration.
    Represent unavailable mathematical facts as explicit theorem hypotheses
    and abstract constructions as parameters; report the result as conditional.
    """
    return await start_verification(declarations, modules, library, constants, papers)


async def start_verification(declarations, modules, library, constants, papers, save=None):
    paper_id = save[0].name if save else None
    if paper_id and paper_id in PAPER_JOBS:
        existing = VERIFICATION_JOBS[PAPER_JOBS[paper_id]]
        if not existing.done():
            return {**await job_response(PAPER_JOBS[paper_id], 0), "paper_id": paper_id}
    if sum(not task.done() for task in VERIFICATION_JOBS.values()) >= 3:
        return {"verified": False, "diagnostic": "Verification queue is full; retry later"}
    job_id = secrets.token_urlsafe(24)
    loop = asyncio.get_running_loop()
    progress = {"phase": "queued", "started": time.monotonic(), "cancel": Event(),
                "wake": asyncio.Event()}
    JOB_PROGRESS[job_id] = progress

    async def verify():
        try:
            return await _verify_declarations(declarations, modules, library, constants,
                                              papers, save, progress=progress)
        finally:
            progress["finished"] = time.monotonic()

    task = asyncio.create_task(verify())
    VERIFICATION_JOBS[job_id] = task
    if paper_id:
        PAPER_JOBS[paper_id] = job_id

    def expire():
        VERIFICATION_JOBS.pop(job_id, None)
        JOB_PROGRESS.pop(job_id, None)
        if paper_id and PAPER_JOBS.get(paper_id) == job_id:
            PAPER_JOBS.pop(paper_id, None)

    task.add_done_callback(lambda _: loop.call_later(600, expire))
    response = await job_response(job_id, VERIFICATION_RESPONSE_WAIT_SECONDS)
    if paper_id and response.get('status') == 'pending':
        response['paper_id'] = paper_id
    return response


async def _verify_declarations(declarations, modules, library, constants, papers=None, save=None, *, progress=None):
    try:
        if library != "mathlib":
            raise ValueError("Use Mathlib")
        if not 1 <= len(declarations) <= 24 or len(modules) > 12:
            raise ValueError("Supply 1–24 declarations and up to 12 modules")
        dependencies = OrderedDict()

        def include(paper_id):
            if paper_id in dependencies:
                return
            if len(dependencies) >= 12:
                raise ValueError("Use up to 12 saved sources including dependencies")
            record = read_paper(paper_id)
            if record["library"] != library:
                raise ValueError("Saved sources must use the same library environment")
            dependencies[paper_id] = record
            for parent in record["papers"]:
                include(parent)
            dependencies.move_to_end(paper_id)

        papers = list(dict.fromkeys(papers or []))
        for paper_id in papers:
            include(paper_id)
        own_modules = modules
        modules = list(dict.fromkeys(
            [module for record in dependencies.values() for module in record["modules"]] + modules))
        if len(modules) > 12:
            raise ValueError("Use up to 12 modules including saved dependencies")
        root, paths = PROJECT, None
        for module in modules:
            _, root, paths = module_environment(library, module)
        allowed = set(constants or [])
        if len(allowed) > 240 or not all(lean_identifier(c) and TOKEN.fullmatch(c) for c in allowed):
            raise ValueError("Invalid Lean constant names")
        terms = TERMS | SUBJECT_TERMS | ANALYSIS_TERMS | {"fun", "in", "by", "let"}
        tactics = TACTICS | SUBJECT_LEMMAS | ANALYSIS_LEMMAS | set("refine rcases calc obtain by let change specialize trans symm congr ext rintro exact_mod_cast norm_num linarith nlinarith ring ring_nf field_simp positivity aesop using generalizing with".split())
        source = ["import " + name for name in dict.fromkeys(modules or ["Std"])]
        for record in dependencies.values():
            source.extend(record["declarations"])
            allowed.update(record["statements"])
        first_new_line = len(source)
        names = []
        statements = {}
        for declaration in declarations:
            name, kind, type_text = (declaration[key] for key in ("name", "kind", "type"))
            if not isinstance(name, str) or not re.fullmatch(r"ChatMath[A-Za-z0-9_]+", name) or name in names:
                raise ValueError("Use a unique name beginning with ChatMath")
            if any(name in record["statements"] for record in dependencies.values()):
                raise ValueError("New declarations must have distinct names from saved declarations")
            if name in allowed:
                allowed.remove(name)
            local_names = declaration.get("local_names", [])
            if (not isinstance(local_names, list) or len(local_names) > 160 or
                    not all(isinstance(v, str) and lean_identifier(v) and "." not in v for v in local_names)):
                raise ValueError("Use simple local binder names")
            local_names = set(local_names)
            prop = checked_line(" ".join(type_text.split()), terms, allowed, locals_=local_names)
            if kind == "def":
                body = checked_line(" ".join(declaration["body"].split()), terms, allowed, locals_=local_names)
                source.append(f"def {name} : {prop} := {body}")
            elif kind == "theorem":
                lines = declaration["proof_lines"]
                if not isinstance(lines, list) or not 1 <= len(lines) <= 96:
                    raise ValueError("Provide 1–96 tactic lines per theorem")
                source.append(f"theorem {name} : {prop} := by")
                for line in lines:
                    if any(c in line for c in "\r\n\t"):
                        raise ValueError("Use spaces for indentation")
                    indent = len(line) - len(line.lstrip(" "))
                    source.append(" " * (2 + indent) + checked_line(line, terms | tactics, allowed, locals_=local_names))
            else:
                raise ValueError("Use def or theorem")
            statements[name] = prop
            names.append(name)
            allowed.add(name)
        own_declarations = source[first_new_line:]
        for name in names:
            source.append(f"#print axioms {name}")
        code = "\n".join(source) + "\n"
        if len(code) > 60000:
            raise ValueError("Lean input is too long")
        if progress is None:
            progress = {"phase": "queued", "cancel": Event(), "wake": asyncio.Event()}
        acquire = asyncio.create_task(ISOLATED_SLOT.acquire())
        wake = asyncio.create_task(progress["wake"].wait())
        try:
            await asyncio.wait({acquire, wake}, return_when=asyncio.FIRST_COMPLETED)
            if progress["cancel"].is_set():
                return {"status": "cancelled", "verified": False}
            progress["phase"] = "running"
            result = await asyncio.to_thread(
                IsolatedLean.run, code, root, paths, timeout=None if save else 600,
                cancel=progress["cancel"])
        finally:
            wake.cancel()
            if acquire.done() and not acquire.cancelled():
                ISOLATED_SLOT.release()
            else:
                acquire.cancel()
        if progress["cancel"].is_set():
            return {"status": "cancelled", "verified": False}
        if result.returncode:
            return {"verified": False, "diagnostic": (result.stdout + result.stderr)[:4000]}
        remaining = result.stdout.strip()
        reports = {}
        for name in reversed(names):
            remaining, marker, report = remaining.rpartition(f"'{name}' ")
            check = axiom_result(report.strip(), {}) if marker else {}
            if not check.get("verified"):
                return {"verified": False, "declaration": name,
                        "axioms": check.get("axioms", []), "diagnostic": "Axiom check failed"}
            reports[name] = check["axioms"]
        response = {"verified": True, "lean_source": code, "declaration_axioms": reports}
        if save:
            target, citation = save
            record = {**response, "paper_id": target.name, "citation": citation,
                      "library": library, "modules": own_modules, "papers": papers,
                      "statements": statements, "declarations": own_declarations}
            progress["phase"] = "saving"

            def persist():
                PAPERS.mkdir(exist_ok=True)
                stage = Path(tempfile.mkdtemp(prefix=".saving-", dir=PAPERS))
                try:
                    (stage / "Proof.lean").write_text(code, encoding="utf-8")
                    (stage / "record.json").write_text(
                        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
                    if target.exists():
                        raise FileExistsError("Source ID already exists")
                    stage.rename(target)
                finally:
                    shutil.rmtree(stage, ignore_errors=True)

            await asyncio.to_thread(persist)
            response["paper_id"] = target.name
        return response
    except (ValueError, OSError, RuntimeError, TypeError, KeyError, AttributeError) as err:
        if progress is not None and progress["cancel"].is_set():
            return {"status": "cancelled", "verified": False}
        return {"verified": False, "diagnostic": str(err)}


@server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
async def lean_find_modules(query: str) -> dict:
    """Find built Mathlib modules by English keywords or Lean source names."""
    try:
        return {"candidates": await asyncio.to_thread(find_modules, query)}
    except (ValueError, OSError) as err:
        return {"diagnostic": str(err)}


@server.tool(
    name="lean_explain_check",
    annotations=ToolAnnotations(
        title="Check a mathematical proof",
        read_only_hint=True,
        destructive_hint=False,
        open_world_hint=False,
    ),
)
async def explain_check(statement: str = "", proof_lines: list[str] | None = None,
                        library: str = "mathlib", module: str = "", declaration: str = "",
                        constants: list[str] | None = None, additional_modules: list[str] | None = None,
                        definition: bool = False, definition_body: str = "") -> dict:
    """Use for math explanations: check a NEW theorem in memory before explaining it.
    For a library theorem specify module and declaration (fully qualified names).
    For advanced arguments with unavailable results, make them explicit
    theorem hypotheses and report conditional verification.
    Set definition=true to inspect an existing definition. For a new definition
    use statement for its type and definition_body for its term. For new proofs
    or definitions, additional_modules adds up to eight built modules from the
    same library. Call lean_find_modules to select imports automatically.
    For existing theorems or new proofs choose Mathlib or a submodule
    when needed. Set constants to the fully qualified Lean constants used
    in statement/proof_lines. Use a specific module when known.
    Returns Lean's actual theorem type and transitive axioms. For a new proof,
    submit a closed single-line Lean proposition and one tactic per proof_lines entry.
    Use one-letter variables (optionally a digit).
    Supports basic logic,
    induction/cases, omega, simp, rw and selected core lemmas; indent nested tactics
    with spaces. No imports, commands or placeholders. Retry errors or label the
    unsupported part. Only verified=true proves the returned statement.
    """
    if declaration or (module and not statement):
        if statement or proof_lines or constants or additional_modules or definition_body:
            return {"verified": False, "diagnostic": "Use either a library theorem or a new proof"}
        try:
            lean, root, paths, source = declaration_input(library, module, declaration, definition)
        except (ValueError, OSError) as err:
            return {"verified": False, "diagnostic": str(err)}
        env = dict(os.environ, LEAN_PATH=paths)
        async with SLOTS:
            try:
                result = await asyncio.to_thread(subprocess.run, [str(lean), "--stdin", "-j1"],
                    input=source, cwd=root, env=env, capture_output=True, encoding="utf-8",
                    errors="replace", timeout=360 if module == "Mathlib" else 85)
            except (OSError, subprocess.TimeoutExpired) as err:
                return {"verified": False, "diagnostic": str(err)}
        if result.returncode:
            return {"verified": False, "diagnostic": (result.stdout + result.stderr)[:2500]}
        stmt, marker, report = result.stdout.rpartition("'" + declaration + "' ")
        if not marker:
            return {"verified": False, "diagnostic": "Missing declaration or axiom report"}
        return axiom_result(report.strip(), {"library": library, "module": module,
            "declaration": declaration, "statement": stmt.strip(), "mode": "existing_definition" if definition else "existing_theorem"})
    proof_lines = proof_lines or []
    try:
        if definition_body and (proof_lines or any(c in definition_body for c in "\r\n")):
            raise ValueError("Submit a single definition term without proof lines")
        if any(c in statement for c in "\r\n") or (not definition_body and not 1 <= len(proof_lines) <= 32):
            raise ValueError("Use a single-line statement and 1-32 proof lines")
        constants = set(constants or [])
        if len(constants) > 100 or not all(lean_identifier(c) and TOKEN.fullmatch(c) for c in constants):
            raise ValueError("Use up to 100 qualified Lean constant names")
        root, paths = PROJECT, None
        if library != "mathlib":
            raise ValueError("Use Mathlib")
        if constants and not module:
            module = "Mathlib"
        if module:
            _, root, paths = module_environment(library, module)
        extra = additional_modules or []
        if len(extra) > 8 or (extra and not module):
            raise ValueError("Supply a primary module and at most eight additional modules")
        for name in extra:
            module_environment(library, name)
        body = checked_line(definition_body, TERMS | ANALYSIS_TERMS | SUBJECT_TERMS, constants) if definition_body else ""
        prop = checked_line(statement, TERMS | ANALYSIS_TERMS | SUBJECT_TERMS, constants)
        lines = []
        for line in proof_lines:
            if any(c in line for c in "\r\n\t"):
                raise ValueError("Use spaces for indentation")
            indent = len(line) - len(line.lstrip(" "))
            lines.append(" " * (2 + indent) + checked_line(line, TERMS | ANALYSIS_TERMS | SUBJECT_TERMS | TACTICS | ANALYSIS_LEMMAS | SUBJECT_LEMMAS, constants))
    except (ValueError, OSError) as err:
        return {"verified": False, "diagnostic": str(err)}
    words = set()
    for raw in [statement, definition_body, *proof_lines]:
        words.update(TOKEN.findall(raw))
    imports, scopes = ([module, *extra] if module else []), []
    for module_name, scope, terms, lemmas in SUBJECTS:
        if words.intersection((terms + " " + lemmas).split()) - {"Type"}:
            imports.append(module_name)
            if scope:
                scopes.append(scope)
    uses_analysis = bool(imports)
    header = "import Std\n"
    if imports:
        header = "module\n" + "".join(f"public import {name}\n" for name in dict.fromkeys(imports))
        header += "public section\n" + "".join(f"open {scope}\n" for scope in scopes)
        paths = paths or os.pathsep.join(str(p.relative_to(PROJECT)) for p in LIB_DIRS)
    if body:
        decl = f"def ChatMathClaim : {prop} := {body}"
    else:
        decl = f"theorem ChatMathClaim : {prop} := by\n" + "\n".join(lines)
    show = "#print" if body else "#check @"
    separator = " " if body else ""
    source = f"{header}{decl}\n{show}{separator}ChatMathClaim\n#print axioms ChatMathClaim\n"
    async with SLOTS:
        try:
            result = await asyncio.to_thread(
                IsolatedLean.run, source, root, paths,
                timeout=360 if module == "Mathlib" else 80 if uses_analysis else 25)
        except (OSError, RuntimeError) as err:
            return {"verified": False, "diagnostic": str(err)}
    output = result.stdout + result.stderr
    if result.returncode:
        return {"verified": False, "diagnostic": output[:2500]}
    checked_type, marker, report = output.rpartition("'ChatMathClaim' ")
    if not marker:
        return {"verified": False, "diagnostic": "Missing axiom report"}
    return axiom_result(report.strip(), {"statement": statement, "checked_type": checked_type.strip(),
        "proof_lines": proof_lines, "lean_source": source, "library": library, "module": module})


def axiom_result(report, details):
    if report == "does not depend on any axioms":
        axioms = []
    else:
        match = re.fullmatch(r"depends on axioms:\s*\[([^\]]*)\]", report)
        if not match:
            return {"verified": False, "diagnostic": "Unrecognized axiom report"}
        axioms = [name.strip() for name in match[1].split(",")]
    ok = not (set(axioms) - {"propext", "Quot.sound", "Classical.choice"})
    return {**details, "verified": ok, "axioms": axioms}


if __name__ == "__main__":
    server.run(transport="stdio")
