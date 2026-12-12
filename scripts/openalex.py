"""Kept for older scripts: the OpenAlex client now lives in pipeline/connectors/openalex.py."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pipeline.connectors.openalex import (SELECT, SEARCH_SELECT, abstract, citing, count, locations, parse_query,  # noqa: E402,F401
                                          search, short, to_record, work_by_doi, works)
