"""Read dated HPO ontologies for independent phenotype-based systems."""

from .models import Ontology
from .ontology import read

__all__ = ["Ontology", "read"]
