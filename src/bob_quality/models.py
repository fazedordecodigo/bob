"""Modelo de domínio. O núcleo não conhece ferramentas."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal, NewType, TypedDict

from bob_quality.churn import ChurnSection, ChurnUnavailable
from bob_quality.messages import Text

GateStatus = Literal["passed", "warn", "failed", "not_run"]
CognitiveLanguage = Literal["python", "typescript"]
SourceLanguage = Literal["python", "typescript"]
CheckerName = Literal["mypy", "pyright", "tsc"]
EscapeCode = Literal["Any", "type: ignore", "as any", "@ts-ignore", "@ts-expect-error"]
MissReason = Literal[
    "missing_executable",
    "unparseable_output",
    "exit_outside_measurement",
    "crashed",
]
ScanMissReason = Literal["unreadable", "tokenize_error"]

SECRET_PREFIX = "secret:"


@dataclass(frozen=True)
class SecretRow:
    file: str
    line: int
    rule_id: str
    digest: str = ""
    end_line: int | None = None

    def __post_init__(self) -> None:
        if self.end_line is None:
            object.__setattr__(self, "end_line", self.line)
        elif self.end_line < self.line:
            raise ValueError("secret end line")

    def target(self) -> str:
        return f"{SECRET_PREFIX}{self.rule_id}:{self.file}:{self.line}"

    def last_line(self) -> int:
        return self.end_line or self.line

    def waiver_id(self) -> str:
        """The report shows `target()`; only `.bob/waivers.yaml` holds the digest."""
        return f"{self.target()}:{self.digest}"


@dataclass(frozen=True)
class WaivedSecret:
    row: SecretRow
    reason: str
    in_diff: bool


@dataclass(frozen=True)
class SecretLedger:
    blocking: tuple[SecretRow, ...] = ()
    outside_diff: tuple[SecretRow, ...] = ()
    waived: tuple[WaivedSecret, ...] = ()

    def __post_init__(self) -> None:
        dropped = tuple(item.row for item in self.waived)
        rows = (*self.blocking, *self.outside_diff, *dropped)
        ids = [row.target() for row in rows]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate secret row")
        _require_sorted(self.blocking)
        _require_sorted(self.outside_diff)
        _require_sorted(dropped)
        for row in rows:
            if row.line < 1:
                raise ValueError("secret line")


def _require_sorted(rows: tuple[SecretRow, ...]) -> None:
    ordered = tuple(sorted(rows, key=lambda row: (row.file, row.line, row.rule_id)))
    if ordered != rows:
        raise ValueError("secret rows are unsorted")


@dataclass(frozen=True)
class CyclomaticFunction:
    """Função com CC. Produzido pelo adaptador lizard a partir da saída bruta."""
    file: str
    name: str
    start_line: int
    end_line: int
    cc: int


@dataclass(frozen=True)
class FileCoverage:
    """Cobertura por linha de um arquivo. Produzido pelo adaptador coverage.py."""
    executed_lines: frozenset[int]
    missing_lines: frozenset[int]


@dataclass(frozen=True)
class FunctionMetric:
    lang: str
    module: str
    name: str
    file: str
    start_line: int
    end_line: int
    cc: int
    coverage: float
    crap: float
    changed: bool
    delta: float | None = None


def qualified_name(name: str, owner: str | None) -> str:
    """`nome` sem dono, `Dono.nome` com dono. O ponto entre classe e método só nasce aqui."""
    return name if owner is None else f"{owner}.{name}"


@dataclass(frozen=True)
class MutationTarget:
    """Função que o gate de mutação mira. Só `adapters.mutmut.mutation_targets` dá `owner`.

    `owner` é a classe que tem o `def` no corpo. Só o método direto de uma classe
    do topo do módulo tem o nome simples da classe, a grafia que o mutmut 3.8 gera.
    Todo outro dono tem ponto e não casa com id nenhum do mutmut.
    `start_line` é a primeira linha que o `mutmut show` imprime. Num método é o
    primeiro decorador. No resto é o `def` medido pelo lizard. `end_line` é a do lizard.
    `qualname` e `key` são métodos, não `@property`, porque o mutmut 3.8 não
    gera mutante para `@property` e o gate deste repositório muta este arquivo.
    """

    file: str
    name: str
    start_line: int
    end_line: int
    owner: str | None = None

    def qualname(self) -> str:
        """`Mutant.function` dos mutantes do alvo, e o nome que o waiver cita."""
        return qualified_name(self.name, self.owner)

    def key(self) -> str:
        """`arquivo::qualname`. Chave do cache, rótulo do relatório e id de waiver."""
        return f"{self.file}::{self.qualname()}"


MutantStatus = Literal["killed", "survived", "timeout", "no_coverage"]


@dataclass(frozen=True)
class Mutant:
    """Mutante. Produzido pelo adaptador mutmut a partir da saída bruta."""
    id: str
    function: str
    file: str
    line: int
    operator: str
    status: MutantStatus
    waiver: str | None = None


@dataclass(frozen=True)
class TestSmell:
    file: str
    line: int
    rule: str
    waiver: str | None = None


@dataclass(frozen=True)
class Clone:
    """Par duplicado. Produzido pelo adaptador jscpd a partir do JSON."""
    first_file: str
    first_start: int
    first_end: int
    second_file: str
    second_start: int
    second_end: int
    lines: int
    tokens: int
    similarity: float | None = None
    kind: str = ""


@dataclass(frozen=True)
class DepViolation:
    """Aresta proibida ou de ciclo. `origin → destination`."""
    origin: str
    destination: str
    rule: Text
    in_diff: bool


VultureKind = Literal[
    "attribute",
    "class",
    "function",
    "import",
    "method",
    "property",
    "variable",
    "unreachable_code",
]

KnipKind = Literal[
    "export",
    "type",
    "enum_member",
    "namespace_member",
    "ns_export",
    "ns_type",
]


@dataclass(frozen=True)
class PythonDead:
    file: str
    line: int
    name: str
    kind: VultureKind
    confidence: int


@dataclass(frozen=True)
class TypeScriptDead:
    file: str
    line: int
    name: str
    kind: KnipKind


DeadSymbol = PythonDead | TypeScriptDead


@dataclass(frozen=True)
class LedgerRow:
    """Definição no diff. `waiver` é o id `dead:` ou None quando a linha conta para o aviso."""
    symbol: DeadSymbol
    waiver: str | None


@dataclass(frozen=True)
class DeadSection:
    """Presente no relatório quando o gate rodou. `rows` vazio continua verdadeiro."""
    rows: tuple[LedgerRow, ...] = ()


@dataclass(frozen=True)
class DiffLine:
    file: str
    line: int


@dataclass(frozen=True)
class LanguageDiff:
    language: str
    percent: float
    uncovered: tuple[DiffLine, ...]


@dataclass(frozen=True)
class DiffCoverage:
    languages: tuple[LanguageDiff, ...]
    unattributed: tuple[DiffLine, ...] = ()


def flatten_uncovered(coverage: DiffCoverage) -> tuple[DiffLine, ...]:
    rows = list(coverage.unattributed)
    for item in coverage.languages:
        rows.extend(item.uncovered)
    return tuple(sorted(rows, key=lambda row: (row.file, row.line)))


@dataclass(frozen=True)
class CognitiveFunction:
    """Função medida.

    O arquivo é posix relativo ao repositório. start_line e end_line são
    inclusivos e cobrem a função inteira. O id de waiver é
    cognitive:<arquivo>:<nome>.
    """

    file: str
    name: str
    start_line: int
    end_line: int
    score: int
    language: CognitiveLanguage

    def __post_init__(self) -> None:
        _reject_cognitive_file(self.file)
        _reject_cognitive_name(self.name)
        _reject_cognitive_span(self.start_line, self.end_line, self.score)

    def waiver_id(self) -> str:
        return f"cognitive:{self.file}:{self.name}"


def _reject_cognitive_file(file: str) -> None:
    path = PurePosixPath(file)
    if path.is_absolute():
        raise ValueError("file must be repo-relative")
    if ".." in path.parts:
        raise ValueError("file must not contain ..")
    if file.startswith("./"):
        raise ValueError("file must not start with ./")


def _reject_cognitive_name(name: str) -> None:
    if name == "":
        raise ValueError("name must not be empty")
    if "\n" in name or "\r" in name:
        raise ValueError("name must not contain a newline")


def _reject_cognitive_span(start_line: int, end_line: int, score: int) -> None:
    if start_line < 1:
        raise ValueError("start_line must be positive")
    if end_line < start_line:
        raise ValueError("end_line must not precede start_line")
    if score < 0:
        raise ValueError("score must not be negative")


@dataclass(frozen=True)
class GateResult:
    name: str
    status: GateStatus
    reason: Text | None = None


class _FocusRequired(TypedDict):
    file: str
    risk: float | str


class FocusRow(_FocusRequired, total=False):
    clone: bool


class _MetricLocation(TypedDict):
    name: str
    file: str
    start_line: int
    crap: float


class _MetricDetails(_MetricLocation, total=False):
    lang: str
    module: str
    end_line: int
    changed: bool
    delta: float | None


class MetricRow(_MetricDetails):
    cc: float
    coverage: float


class _LegacyDebtRow(_MetricDetails, total=False):
    cc: float
    coverage: float


DebtRow = MetricRow | _LegacyDebtRow


class WaiverRow(TypedDict):
    id: str
    reason: str
    author: str
    date: str


class _SurvivorLocation(TypedDict):
    id: str
    function: str
    file: str
    line: int


class SurvivorRow(_SurvivorLocation, total=False):
    operator: str | None
    status: MutantStatus
    waiver: str | None
    blocking: bool
    target: str | None


class UncoveredFunction(TypedDict):
    file: str
    function: str
    count: int


class NoCoverage(TypedDict):
    total: int
    functions: list[UncoveredFunction]


class MutationSummary(TypedDict, total=False):
    remutated: list[str]
    reused: list[str]
    no_coverage: NoCoverage


class MeasuredCheckerJson(TypedDict):
    language: SourceLanguage
    tool: CheckerName
    outcome: Literal["measured"]


class _UnmeasuredCheckerRequired(TypedDict):
    language: SourceLanguage
    tool: CheckerName
    outcome: Literal["unmeasured"]
    reason: MissReason


class UnmeasuredCheckerJson(_UnmeasuredCheckerRequired, total=False):
    detail: str


class DiagnosticFindingJson(TypedDict):
    kind: Literal["diagnostic"]
    disposition: Literal["blocking", "waived", "off_diff"]
    file: str
    line: int
    code: str
    tool: CheckerName
    waiver_id: str


class EscapeFindingJson(TypedDict):
    kind: Literal["escape"]
    disposition: Literal["blocking", "waived"]
    file: str
    line: int
    code: EscapeCode
    waiver_id: str


class UnscannedFileJson(TypedDict):
    file: str
    reason: ScanMissReason


class _TypingJsonRequired(TypedDict):
    absent: list[SourceLanguage]
    checkers: list[MeasuredCheckerJson | UnmeasuredCheckerJson]
    findings: list[DiagnosticFindingJson | EscapeFindingJson]


class TypingJson(_TypingJsonRequired, total=False):
    unscanned: list[UnscannedFileJson]


class TypingFindingRow(TypedDict):
    file: str
    line: int
    code: str
    disposition: str
    waiver_id: str


class SavedTyping(TypedDict):
    """Seção `typing` lida de um report.json, inteira; o tipo nomeia só as colunas que o Markdown usa."""

    findings: list[TypingFindingRow]


@dataclass
class Report:
    schema_version: int
    commit: str
    base: str
    generated_at: str
    tool_versions: dict[str, str]
    gates: list[GateResult]
    focus: list[FocusRow]
    top_crap: list[MetricRow]
    old_debt: list[DebtRow] = field(default_factory=list)
    dependencies: list[dict[str, object]] = field(default_factory=list)
    old_dependencies: list[dict[str, object]] = field(default_factory=list)
    clones: list[Clone] = field(default_factory=list)
    reproduce: str = ""
    exit_code: int = 0
    waivers: list[WaiverRow] = field(default_factory=list)
    survivors: list[SurvivorRow] = field(default_factory=list)
    mutation: MutationSummary | None = None
    diff_coverage: DiffCoverage | None = None
    test_smells: tuple[TestSmell, ...] | None = None
    cognitive: list[CognitiveFunction] = field(default_factory=list)
    churn: ChurnSection = field(default_factory=ChurnUnavailable)
    supply: SupplyReport | None = None
    security: SecurityReport | None = None
    typing: TypingJson | SavedTyping | None = None
    secrets: SecretLedger | None = None
    dead_code: DeadSection | None = None


SupplyLanguage = Literal["python", "typescript"]
SupplyIndex = Literal["pypi", "npm"]
AdvisorySeverity = Literal["CRITICAL", "HIGH", "MODERATE", "LOW"]
UndecidedCause = Literal["timeout", "dns", "undecided"]
AdvisoryGap = Literal["timeout", "dns", "undecided", "no_severity"]


@dataclass(frozen=True)
class MissingPackage:
    index: SupplyIndex
    name: str
    file: str
    line: int
    kind: Literal["missing"] = "missing"


@dataclass(frozen=True)
class UndeclaredImport:
    file: str
    module: str
    line: int
    kind: Literal["undeclared"] = "undeclared"


@dataclass(frozen=True)
class Advisory:
    advisory_id: str
    index: SupplyIndex
    name: str
    severity: AdvisorySeverity
    file: str
    line: int
    kind: Literal["advisory"] = "advisory"


@dataclass(frozen=True)
class UnverifiedExistence:
    index: SupplyIndex
    name: str
    file: str
    line: int
    cause: UndecidedCause
    kind: Literal["unverified"] = "unverified"
    question: Literal["existence"] = "existence"


@dataclass(frozen=True)
class UnverifiedAdvisory:
    index: SupplyIndex
    name: str
    file: str
    line: int
    cause: AdvisoryGap
    advisory_id: str | None = None
    kind: Literal["unverified"] = "unverified"
    question: Literal["advisory"] = "advisory"


SupplyFinding = (
    MissingPackage | UndeclaredImport | Advisory | UnverifiedExistence | UnverifiedAdvisory
)
Waiverable = MissingPackage | UndeclaredImport | Advisory
Warner = UnverifiedExistence | UnverifiedAdvisory | Advisory


@dataclass(frozen=True)
class RowBlock:
    finding: Waiverable
    effect: Literal["block"] = "block"


@dataclass(frozen=True)
class RowWarn:
    finding: Warner
    effect: Literal["warn"] = "warn"


@dataclass(frozen=True)
class RowWaived:
    finding: Waiverable
    waiver_id: str
    effect: Literal["waived"] = "waived"


SupplyRow = RowBlock | RowWarn | RowWaived


@dataclass(frozen=True)
class SupplyReport:
    measured: tuple[SupplyLanguage, ...]
    skipped: tuple[SupplyLanguage, ...]
    rows: tuple[SupplyRow, ...]


Severity = NewType("Severity", str)


@dataclass(frozen=True)
class Finding:
    tool: str
    rule: str
    file: str
    line: int
    end_line: int
    severity: Severity


@dataclass(frozen=True)
class Fail:
    finding: Finding
    kind: Literal["fail"] = "fail"


@dataclass(frozen=True)
class Warn:
    finding: Finding
    kind: Literal["warn"] = "warn"


@dataclass(frozen=True)
class Waived:
    finding: Finding
    reason: str
    kind: Literal["waived"] = "waived"

    def __post_init__(self) -> None:
        if self.reason == "":
            raise ValueError("reason")


@dataclass(frozen=True)
class OffDiff:
    finding: Finding
    kind: Literal["off_diff"] = "off_diff"


Judged = Fail | Warn | Waived | OffDiff


@dataclass(frozen=True)
class Measured:
    tool: str
    version: str
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Unmeasured:
    tool: str
    reason: Text


@dataclass(frozen=True)
class SecurityReport:
    findings: tuple[Judged, ...]
    unmeasured: tuple[str, ...]
