"""Группировка, дедупликация, сопоставление и фильтрация коллекций."""

from .collection_utils import CollectionMergeResult, CollectionUtils, DeduplicationResult
from .filter_utils import FieldDef, FilterCore
from .matchers import Matcher
from .similarity_utils import SimilarityUtils

__all__ = (
    "CollectionMergeResult",
    "CollectionUtils",
    "DeduplicationResult",
    "FieldDef",
    "FilterCore",
    "Matcher",
    "SimilarityUtils",
)
