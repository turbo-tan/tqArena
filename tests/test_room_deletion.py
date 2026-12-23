import asyncio
import os
from pathlib import Path
import tempfile
import httpx
import pytest
from tq_arena.store import DuckDBStore


def test_delete_cascades_only_own_room(tmp_path):
    store = DuckDBStore(tmp_path / 'history.duckdb')
    a, b = store.create_room({}), store.create_room({})
    for room in (a,b):
        rid=room['id']
        store.put_room_participant(rid, dict(slug='agent',profile_id='p',role='tester',card={},muted=False,pinned=False,budget={}))
        store.append_room_message(rid,'human','human','hello')
        store.set_room_cursor(rid,'agent',1)
        store.room_decision(rid,1,'route',{})
        store.start_room_run(rid,'agent','run-'+rid,None)
    assert store.delete_room(a['id'])
    assert store.room(a['id']) is None
    for table in ('room_messages','room_participants','room_cursors','room_decisions'):
        assert store._q(f'SELECT * FROM {table} WHERE room_id=?',[a['id']])==[]
    assert store._q('SELECT * FROM request_runs WHERE session_id=?',[a['id']])==[]
    assert len(store.room(b['id'])['messages'])==2
    assert not store.delete_room(a['id'])
    store.close()


def test_transaction_rolls_back(tmp_path):
    store = DuckDBStore(tmp_path / 'history.duckdb')
    room=store.create_room({}); store.append_room_message(room['id'],'human','human','retain')
    store._db.execute('DROP TABLE room_cursors')
    import duckdb
    with pytest.raises(duckdb.CatalogException):store.delete_room(room['id'])
    assert store.room(room['id'])['messages'][0]['content']=='retain'
    store.close()


def test_endpoint_active_unknown_and_success(tmp_path, monkeypatch):
    from tq_arena import server
    monkeypatch.setattr(server.vault, 'path', tmp_path / 'config.json')
    store=DuckDBStore(tmp_path/'api.duckdb')
    monkeypatch.setattr(server,'get_store',lambda:store)
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            rid=store.create_room({})['id']
            task=asyncio.create_task(asyncio.sleep(60));server.rooms_manager.tasks[rid]=task
            try:
                assert (await client.delete('/api/rooms/'+rid)).status_code==409
                assert store.room(rid)
            finally:
                task.cancel();await asyncio.gather(task,return_exceptions=True)
                server.rooms_manager.tasks.pop(rid)
            assert (await client.delete('/api/rooms/'+rid)).status_code==200
            assert (await client.delete('/api/rooms/'+rid)).status_code==404
    asyncio.run(scenario());store.close()
