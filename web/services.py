"""Composition shared by the HTTP and in-process CLI analysis entry points."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import platforms
from web import library, summarization
from web.analysis import AnalysisDependencies, AnalysisService


def create_analysis_service(
    database: Path,
    archives: Path,
    *,
    dependencies: AnalysisDependencies | None = None,
    bullet_count: int = 6,
) -> AnalysisService:
    if dependencies is None:
        dependencies = AnalysisDependencies(
            resolve_content=platforms.resolve_content,
            summarize_with_llm=summarization.summarize_with_llm,
            summarize_locally=partial(summarization.summarize_locally, bullet_count=bullet_count),
            save_analysis=partial(library.save_analysis, db_path=database),
            update_archive=library.update_archive,
            update_analysis_pic=library.update_analysis_pic,
        )
    return AnalysisService(db_path=database, archive_dir=archives, dependencies=dependencies)
