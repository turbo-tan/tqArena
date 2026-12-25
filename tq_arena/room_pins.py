"""Pinned Rooms: they stay at the top of the list, for example one Room for the whole team."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictBool


class Pin(BaseModel):
    pinned: StrictBool


def install(server):
    router = APIRouter()

    @router.put("/api/rooms/{rid}/pin")
    async def pin(rid: str, value: Pin):
        if not server.get_store().pin_room(rid, value.pinned):
            raise HTTPException(404, "Room not found")
        return {"pinned": value.pinned}

    server.app.include_router(router)
