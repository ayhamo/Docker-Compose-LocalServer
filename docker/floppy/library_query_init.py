"""One engine for every list-shaped library surface.

A surface describes what it wants as a ``LibraryQuery`` and asks
``LibraryQueryExecutor`` for a page; see ``docs/architecture/library-query.md``.
"""

from app.library_query.executor import LibraryQueryExecutor, Page
from app.library_query.spec import FilterValues, LibraryQuery, SortSpec

__all__ = ["FilterValues", "LibraryQuery", "LibraryQueryExecutor", "Page", "SortSpec"]

# --- Floppy mirror override (custom/server/library_query_init.py) -----------
# Upstream #1697 made "Last Watched" on the media list and Home fall back from
# end_date to progressed_at for every status, so Planning/Dropped rows with no
# watch date sort among watched ones. Keep the previous order: the plain
# end_date sort, with undated rows last. Remove this block (and the compose
# mount) once upstream limits the fallback to in-progress items.
from app.library_query import adapters as _adapters


def _keep_end_date_sort(sort_key: str) -> str:
    """Leave the surface's sort key as chosen (pre-#1697 behaviour)."""
    return sort_key


_adapters.last_watched_sort_key = _keep_end_date_sort
