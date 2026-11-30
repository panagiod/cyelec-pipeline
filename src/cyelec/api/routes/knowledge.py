"""Read-only Engineering Knowledge DB search, room-provision & reference routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from cyelec.api.context import AppContext
from cyelec.knowledge import load_knowledge_db
from cyelec.knowledge.models import (
    KnowledgeReference,
    KnowledgeSearchHit,
    RoomElectricalProvision,
)
from cyelec.models.building import RoomType


class KnowledgeSearchResponse(BaseModel):
    """Search hits across the cited CyElec Engineering Knowledge DB."""

    query: str
    total: int
    hits: list[KnowledgeSearchHit]
    references: dict[str, KnowledgeReference]


class KnowledgeRoomResponse(BaseModel):
    """Authoritative electrical provision & citations for a canonical RoomType."""

    room_type: str
    provision: RoomElectricalProvision
    references: list[KnowledgeReference]


class KnowledgeReferencesResponse(BaseModel):
    """Complete catalog of cited standards, handbooks & codes in the Knowledge DB."""

    version: str
    references: list[KnowledgeReference]


def build_knowledge_router(_ctx: AppContext) -> APIRouter:
    """Register read-only Knowledge DB query endpoints for the CAD Workbench."""
    router = APIRouter(prefix="/v1/knowledge", tags=["knowledge"])

    @router.get("/search", response_model=KnowledgeSearchResponse)
    def search_knowledge(
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=10, ge=1, le=30),
    ) -> KnowledgeSearchResponse:
        kb = load_knowledge_db()
        hits = kb.search(q, limit=limit) if q.strip() else []
        cited_ids = {rid for h in hits for rid in h.ref_ids}
        refs = {
            rid: kb.references_by_id[rid] for rid in sorted(cited_ids) if rid in kb.references_by_id
        }
        return KnowledgeSearchResponse(
            query=q.strip(),
            total=len(hits),
            hits=hits,
            references=refs,
        )

    @router.get("/room/{room_type}", response_model=KnowledgeRoomResponse)
    def get_room_knowledge(room_type: str) -> KnowledgeRoomResponse:
        kb = load_knowledge_db()
        try:
            rt = RoomType(room_type.strip().lower())
        except ValueError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"Unknown canonical room_type '{room_type}'.",
            ) from exc
        prov = kb.get_room_provision(rt)
        refs = [kb.references_by_id[r] for r in prov.ref_ids if r in kb.references_by_id]
        return KnowledgeRoomResponse(
            room_type=rt.value,
            provision=prov,
            references=refs,
        )

    @router.get("/references", response_model=KnowledgeReferencesResponse)
    def list_knowledge_references() -> KnowledgeReferencesResponse:
        kb = load_knowledge_db()
        return KnowledgeReferencesResponse(
            version=kb.references_catalog.db_version,
            references=list(kb.references_catalog.references),
        )

    return router
