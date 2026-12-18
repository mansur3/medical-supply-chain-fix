"""RAGnarök governed claims assistant.

The package separates document ingestion, authority-aware retrieval, read-only
database access, deterministic money rules, guards, conversation state, and the
answer composer.  The language model is not trusted with arithmetic.
"""

__all__ = ["__version__"]
__version__ = "1.0.0"
