import os
import re
from typing import List, Optional


def _pkg_version(name: str) -> str:
    """Best-effort installed-package version via importlib.metadata; "" if the package
    isn't installed. Lets identity() report the embedder's provenance WITHOUT importing the
    (heavy) library or loading a model."""
    try:
        from importlib.metadata import version, PackageNotFoundError
        try:
            return version(name)
        except PackageNotFoundError:
            return ""
    except Exception:
        return ""


def embed_documents(embedder, texts: List[str]) -> List[List[float]]:
    """Embed PASSAGES with `embedder`: its ``embed_documents`` when it has one, else ``embed``.

    Retrieval encoders are asymmetric (BGE/Arctic prefix the QUERY with an instruction; nomic
    prefixes both sides differently), so the document side and the query side must go through
    different methods. Duck-typed on purpose: every bundled embedder defines both, but a custom
    ``CG_EMBEDDER=pkg.module:attr`` class or a test double may define only ``embed`` — which is
    exactly right for a symmetric model, and keeps every existing adapter working unchanged."""
    fn = getattr(embedder, "embed_documents", None)
    return (fn if callable(fn) else embedder.embed)(list(texts))


def embed_query(embedder, texts: List[str]) -> List[List[float]]:
    """Embed search QUERIES with `embedder` — see `embed_documents` for why this is separate."""
    fn = getattr(embedder, "embed_query", None)
    return (fn if callable(fn) else embedder.embed)(list(texts))


def document_context(title: Optional[str], heading_path: Optional[str]) -> str:
    """The framing a DOCUMENT chunk is embedded with: "<title> > <heading path>".

    A chunk out of context is often ambiguous — "Termination. Either party may…" says nothing about
    WHICH agreement — and a contextual encoder uses the framing the way a reader uses a running
    header. It is used for the EMBEDDING only: stored chunk text, FTS rows, citations and offsets
    never see it (a citation must still slice `document.text[char_start:char_end]` exactly).

    `title` is the document's source name with a trailing file extension dropped ("MSA 2024.pdf"
    -> "MSA 2024"); an empty title and an empty path give "" (no framing at all)."""
    t = (title or "").strip()
    t = _EXT.sub("", t) if t else t
    parts = [p for p in (t, (heading_path or "").strip()) if p]
    return " > ".join(parts)


def render_with_context(context: str, chunk: str) -> str:
    """The exact string embedded for a chunk with a context (see `document_context`)."""
    return f"{context}\n\n{chunk}" if context else chunk


_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")


class _SymmetricMixin:
    """``embed_query``/``embed_documents`` for a model with no query/passage distinction: both are
    plain ``embed``. model2vec and all-MiniLM-L6-v2 are symmetric.

    ``contextualize_documents``: the Projector frames each document chunk with "title > heading
    path" before embedding it (embed.document_context). MEASURED on the bundled model2vec default,
    not assumed: on tests/eval/paraphrase.py vector-only recall@1 rose 0.643 -> 0.821 and hybrid
    recall@1 0.607 -> 0.750, answer-bearing recall@1 0.929 -> 1.000; on BEIR SciFact nDCG@10
    0.488 -> 0.506. Stored text, FTS and citations never see the framing. An existing memory's
    chunks pick it up when they are next re-embedded (their cache key includes the framing)."""

    contextualize_documents = True

    def embed_query(self, texts: List[str]) -> List[List[float]]:
        return self.embed(texts)

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return self.embed(texts)


class STEmbedder(_SymmetricMixin):
    """EmbeddingAdapter: local sentence-transformers model (no API key). Heavier install
    (pulls torch) — offered as the optional ``[st]`` quality upgrade. Callers depend only on
    ``.dim`` and ``.embed(texts) -> list[list[float]]`` plus ``.identity()``."""

    MODEL = "all-MiniLM-L6-v2"
    # Pin the exact HuggingFace commit so a first-use download is reproducible and can't be
    # silently swapped by an upstream re-push (supply-chain hardening). Bump deliberately.
    # Revision = the `refs/heads/main` commit of sentence-transformers/all-MiniLM-L6-v2.
    REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    dim = 384

    def __init__(self):
        self._model = None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.MODEL, revision=self.REVISION)
        return self._model

    def embed(self, texts: List[str]) -> List[List[float]]:
        return [[float(x) for x in v] for v in self._load().encode(list(texts))]

    def identity(self) -> dict:
        # Available WITHOUT loading the model (no torch import): dim/model are fixed, and the
        # version is read from package metadata in a try/except (→ "" if not installed).
        return {"provider": "sentence-transformers", "model": self.MODEL,
                "version": _pkg_version("sentence-transformers"), "dim": self.dim,
                "normalize": False}

    def identity_string(self) -> str:
        # Stable cache namespace: a different provider/model/dim yields different keys, so an
        # embedding cache never serves wrong-dim/wrong-model vectors (Plan P1a).
        d = self.identity()
        return f"{d['provider']}:{d['model']}:{d.get('version') or ''}:{d['dim']}"


# Back-compat alias: existing importers (server, tests, downstream) referenced LocalEmbedder.
LocalEmbedder = STEmbedder


# The lightweight default: model2vec static embeddings (MIT, ~30MB, no torch). Swappable —
# the whole point of the Embedder abstraction is that this default can be flipped in one line.
MODEL2VEC_MODEL = "minishlab/potion-base-8M"
# Pin the exact HuggingFace commit (refs/heads/main of minishlab/potion-base-8M) so a first-use
# download is reproducible and can't be silently swapped upstream (supply-chain hardening).
MODEL2VEC_REVISION = "bf8b056651a2c21b8d2565580b8569da283cab23"


def pinned_model_is_cached() -> bool:
    """True when the pinned default (model2vec) embedding model is already in the HuggingFace
    cache — i.e. the first embed will NOT pause for a download.

    A pure CACHE PROBE: ``local_files_only=True`` never touches the network, and any failure
    (nothing cached yet, no hub installed, an unreadable cache dir) simply means "we can't
    prove it's cached", so it returns False. It lives here, next to the model pin it probes,
    so demo's first-run heads-up and the setup wizard's warmup detection can never disagree
    about what "cached" means."""
    try:
        from huggingface_hub import snapshot_download
        snapshot_download(MODEL2VEC_MODEL, revision=MODEL2VEC_REVISION, local_files_only=True)
        return True
    except Exception:
        return False


class Model2VecEmbedder(_SymmetricMixin):
    """Lightweight default embedder: model2vec static/ONNX-free embeddings (no torch), so a
    zero-config install stays small and fast. Same interface as STEmbedder (``.dim`` is read
    from the loaded model, ``.embed`` returns plain float lists, ``.identity()``)."""

    def __init__(self):
        self._model = None
        self._dim = None

    def _load(self):
        if self._model is None:
            from model2vec import StaticModel
            # model2vec's StaticModel.from_pretrained has no `revision` kwarg, so pin the exact
            # commit by resolving it to a local snapshot first (snapshot_download is cached and
            # network-free once present) and loading from that folder.
            from huggingface_hub import snapshot_download
            folder = snapshot_download(MODEL2VEC_MODEL, revision=MODEL2VEC_REVISION)
            self._model = StaticModel.from_pretrained(folder)
            # Read the dimension from the loaded model rather than hardcoding it.
            self._dim = int(self._model.dim)
        return self._model

    @property
    def dim(self) -> int:
        # `.dim` is read from the loaded model (not hardcoded). It's exposed as a property that
        # loads on access so callers that read `.dim` BEFORE embedding — e.g. Projector.project()
        # calling ensure_schema(embedder.dim) — get the real dimension, not None. model2vec load
        # is cheap (no torch).
        if self._dim is None:
            self._load()
        return self._dim

    def embed(self, texts: List[str]) -> List[List[float]]:
        vecs = self._load().encode(list(texts))
        return [[float(x) for x in v] for v in vecs]

    def identity(self) -> dict:
        return {"provider": "model2vec", "model": MODEL2VEC_MODEL,
                "version": _pkg_version("model2vec"), "dim": self.dim, "normalize": True}

    def identity_string(self) -> str:
        # Stable cache namespace (see STEmbedder.identity_string).
        d = self.identity()
        return f"{d['provider']}:{d['model']}:{d.get('version') or ''}:{d['dim']}"


class _CustomEmbedderAdapter:
    """Wraps a user-supplied embedder so callers can rely on the full contract
    (``.dim``, ``.embed``, ``.identity``, ``.identity_string``) even when the custom class
    implements only the required subset. ``identity()`` is augmented with the import spec so
    two different custom embedders can never be mistaken for each other by the migration
    guard, and ``identity_string()`` is synthesized when the inner class doesn't provide one
    (it namespaces the embed cache — see STEmbedder.identity_string)."""

    def __init__(self, inner, spec: str):
        for attr in ("embed", "identity"):
            if not callable(getattr(inner, attr, None)):
                raise TypeError(
                    f"custom embedder {spec!r} must define a callable .{attr}(); see the "
                    "embedder contract in canongraph/embed.py")
        ident = inner.identity()
        if not isinstance(ident, dict) or not ident.get("provider") or not ident.get("model"):
            raise TypeError(
                f"custom embedder {spec!r}: identity() must return a dict with non-empty "
                f"'provider' and 'model' keys, got {ident!r}")
        dim = getattr(inner, "dim", None) or ident.get("dim")
        if not isinstance(dim, int) or dim <= 0:
            raise TypeError(
                f"custom embedder {spec!r} must expose a positive integer dimension via "
                f".dim or identity()['dim'], got {dim!r}")
        self._inner, self._spec, self.dim = inner, spec, dim

    def embed(self, texts: List[str]) -> List[List[float]]:
        return [[float(x) for x in v] for v in self._inner.embed(list(texts))]

    def embed_query(self, texts: List[str]) -> List[List[float]]:
        # The inner class's own query/document methods when it has them (an asymmetric model);
        # otherwise plain embed — so a custom embedder that predates the split keeps working.
        return [[float(x) for x in v] for v in embed_query(self._inner, list(texts))]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [[float(x) for x in v] for v in embed_documents(self._inner, list(texts))]

    @property
    def contextualize_documents(self) -> bool:
        return bool(getattr(self._inner, "contextualize_documents", False))

    def identity(self) -> dict:
        return dict(self._inner.identity(), dim=self.dim, spec=self._spec)

    def identity_string(self) -> str:
        inner_fn = getattr(self._inner, "identity_string", None)
        if callable(inner_fn):
            return inner_fn()
        d = self.identity()
        return f"{d['provider']}:{d['model']}:{d.get('version') or ''}:{d['dim']}"


def load_custom_embedder(spec: str):
    """Load a user-supplied embedder from an import spec ``"pkg.module:attr"``. The attr may
    be an embedder class, a zero-arg factory, or a ready instance. Lets deployments with
    existing embedding infrastructure plug it in (set ``CG_EMBEDDER=pkg.module:attr``)
    instead of running a second pipeline beside the bundled ones."""
    mod_name, _, attr = spec.partition(":")
    if not mod_name or not attr:
        raise ValueError(
            f"custom embedder spec {spec!r} must look like 'pkg.module:attr'")
    import importlib
    try:
        mod = importlib.import_module(mod_name)
    except ImportError as e:
        raise RuntimeError(
            f"cannot import module {mod_name!r} for custom embedder spec {spec!r}") from e
    obj = getattr(mod, attr, None)
    if obj is None:
        raise RuntimeError(f"module {mod_name!r} has no attribute {attr!r} (spec {spec!r})")
    inner = obj() if isinstance(obj, type) or callable(obj) else obj
    return _CustomEmbedderAdapter(inner, spec)


def make_embedder(name: str = None):
    """Select an embedder by name (defaults to CG_EMBEDDER, then "model2vec"). The lightweight
    model2vec default keeps a zero-config install small/fast; "st" opts into the heavier
    sentence-transformers quality upgrade (requires the [st] extra); a ``pkg.module:attr``
    spec injects a custom embedder (see load_custom_embedder)."""
    name = name or os.getenv("CG_EMBEDDER", "model2vec")
    if name == "model2vec":
        return Model2VecEmbedder()
    # "onnx" / "onnx:<model>" — a transformer encoder on onnxruntime (no torch); see onnx_embed.py.
    # Checked BEFORE the generic "pkg.module:attr" branch, which would otherwise try to import a
    # module called "onnx".
    if name == "onnx" or name.startswith("onnx:"):
        from . import onnx_embed
        model = name.partition(":")[2] or onnx_embed.DEFAULT_MODEL
        if not onnx_embed.available():
            why = onnx_embed.unavailable_reason() or ""
            if why.startswith(("ImportError", "ModuleNotFoundError")) and "partially" not in why:
                raise RuntimeError(
                    f"the {name!r} embedder requires onnxruntime + tokenizers, which are not "
                    f'installed ({why}); install them with: pip install "canongraph[onnx]"')
            raise RuntimeError(f"the {name!r} embedder could not load onnxruntime/tokenizers: {why}")
        return onnx_embed.OnnxEmbedder(model)
    if name == "st":
        try:
            import sentence_transformers  # noqa: F401
        except ImportError as e:
            raise RuntimeError(
                "the 'st' embedder requires sentence-transformers, which is not installed; "
                'install it with: pip install "canongraph[st]"') from e
        return STEmbedder()
    if ":" in name:
        return load_custom_embedder(name)
    raise ValueError(
        f"unknown embedder {name!r} (expected 'model2vec', 'st', 'onnx[:<model>]', or a "
        "'pkg.module:attr' "
        "custom spec); set CG_EMBEDDER accordingly")
