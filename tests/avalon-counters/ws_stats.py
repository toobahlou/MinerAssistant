"""Runs INSIDE the throwaway HA container (aiohttp is there). Reads {token, ids, start, end, types} as JSON on stdin,
asks HA the same websocket call the card makes, prints the reply as JSON."""
import asyncio, json, sys
import aiohttp

async def main(a):
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": a["token"]})
            r = await ws.receive_json()
            assert r["type"] == "auth_ok", r
            await ws.send_json({"id": 1, "type": "recorder/statistics_during_period", "start_time": a["start"], "end_time": a["end"],
                                "statistic_ids": a["ids"], "period": "hour", "types": a["types"]})
            r = await ws.receive_json()
            print(json.dumps(r.get("result", r)))

asyncio.run(main(json.loads(sys.stdin.read())))
