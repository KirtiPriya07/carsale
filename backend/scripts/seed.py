"""Idempotent seed: tenant + 200 vehicles (with embeddings) + images. Safe to run on every deploy.

    backend/.venv/Scripts/python backend/scripts/seed.py [--no-embed]

- Upserts by natural keys (tenant slug, (tenant_id, short_id)); rerunning changes nothing if inputs didn't.
- Embeddings are cached by sha256(search_text) in data/cache/embeddings.json -> reruns cost nothing.
- Embedding/datagen token usage is written to usage_events with idempotent response_ids (MeteredClient rule).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import get_settings  # noqa: E402
from app.db.base import SessionLocal, engine  # noqa: E402
from app.db.models import Tenant, UsageEvent, Vehicle, VehicleImage  # noqa: E402
from app.usage.pricing import cost_usd  # noqa: E402

INVENTORY = ROOT / "data" / "inventory.json"
IMAGES = ROOT / "data" / "images.json"
EMB_CACHE = ROOT / "data" / "cache" / "embeddings.json"
DATAGEN_USAGE = ROOT / "data" / "cache" / "datagen_usage.json"
BATCH = 32


def search_text(v: dict[str, Any]) -> str:
    """The document that gets embedded. Facts + LLM copy, so semantic queries match both."""
    energy = f"{v['ev_range_mi']} mile range" if v["fuel"] == "electric" else f"{v['mpg']} mpg"
    return (
        f"{v['year']} {v['make']} {v['model']} {v['variant']}. {v['category'].replace('_', ' ')}, "
        f"{v['body_type']}, {v['fuel']}, {v['transmission']}, {v['power_hp']}hp, {energy}. "
        f"{v['seats']} seats, {v['boot_l']} litre boot, {v['colour']}. "
        f"Features: {', '.join(v['features'])}. {v.get('description', '')} "
        f"Ideal for: {', '.join(v.get('ideal_for', []))}."
    )


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:24]


async def embed_all(texts: list[str]) -> tuple[dict[str, list[float]], int]:
    s = get_settings()
    cache: dict[str, list[float]] = (
        json.loads(EMB_CACHE.read_text(encoding="utf-8")) if EMB_CACHE.exists() else {}
    )
    todo = [t for t in dict.fromkeys(texts) if _h(t) not in cache]
    tokens = 0
    if todo:
        print(f"Embedding {len(todo)} texts with {s.mistral_embed_model} ({len(texts) - len(todo)} cached)")
        from mistralai.client import Mistral
        from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

        client = Mistral(api_key=s.mistral_api_key.get_secret_value())
        for i in range(0, len(todo), BATCH):
            chunk = todo[i : i + BATCH]
            async for attempt in AsyncRetrying(
                retry=retry_if_exception(lambda e: (getattr(e, "status_code", 0) or 0) in (429, 500, 502, 503)),
                stop=stop_after_attempt(5), wait=wait_exponential_jitter(initial=1, max=20), reraise=True):
                with attempt:
                    r = await client.embeddings.create_async(model=s.mistral_embed_model, inputs=chunk)
            tokens += r.usage.prompt_tokens or 0
            for t, d in zip(chunk, r.data, strict=True):
                cache[_h(t)] = list(d.embedding or [])
        EMB_CACHE.parent.mkdir(parents=True, exist_ok=True)
        EMB_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    return {t: cache[_h(t)] for t in texts}, tokens


def fake_vectors(texts: list[str], dim: int) -> dict[str, list[float]]:
    """Deterministic stand-ins so CI can run the database tests without a provider key. Not semantically useful."""
    out = {}
    for t in texts:
        raw = hashlib.shake_256(t.encode()).digest(dim)
        out[t] = [(b - 127.5) / 127.5 for b in raw]
    return out


async def main(embed: bool, fake: bool = False) -> None:
    s = get_settings()
    tenant_cfg = yaml.safe_load((s.tenants_dir / f"{s.tenant_slug}.yaml").read_text(encoding="utf-8"))
    vehicles: list[dict[str, Any]] = json.loads(INVENTORY.read_text(encoding="utf-8"))["vehicles"]
    texts = [search_text(v) for v in vehicles]
    if fake:
        vectors, embed_tokens = fake_vectors(texts, s.embed_dim), 0
    else:
        vectors, embed_tokens = await embed_all(texts) if embed else ({}, 0)

    async with SessionLocal() as db:
        await db.execute(
            insert(Tenant)
            .values(slug=tenant_cfg["slug"], name=tenant_cfg["name"], config=tenant_cfg)
            .on_conflict_do_update(index_elements=["slug"],
                                   set_={"name": tenant_cfg["name"], "config": tenant_cfg})
        )
        tenant_id = (await db.execute(select(Tenant.id).where(Tenant.slug == tenant_cfg["slug"]))).scalar_one()

        cols = {c.name for c in Vehicle.__table__.columns} - {"id", "created_at", "updated_at"}
        rows = []
        for v, text in zip(vehicles, texts, strict=True):
            row = {k: v.get(k) for k in cols if k in v}
            row.update(tenant_id=tenant_id, search_text=text, description=v.get("description", ""),
                       selling_points=v.get("selling_points", []))
            if embed or fake:
                row["embedding"] = vectors[text]
            rows.append(row)
        stmt = insert(Vehicle).values(rows)
        update_cols = {c: stmt.excluded[c] for c in rows[0] if c not in ("tenant_id", "short_id")}
        await db.execute(stmt.on_conflict_do_update(index_elements=["tenant_id", "short_id"], set_=update_cols))

        if IMAGES.exists():
            manifest: dict[str, list[dict[str, Any]]] = json.loads(IMAGES.read_text(encoding="utf-8"))
            img_cols = {c.name for c in VehicleImage.__table__.columns} - {"id", "created_at"}
            await db.execute(delete(VehicleImage).where(VehicleImage.model_key.in_(list(manifest))))
            img_rows = [{k: i.get(k) for k in img_cols} for imgs in manifest.values() for i in imgs]
            if img_rows:
                await db.execute(insert(VehicleImage).values(img_rows))

        # Ledger rows for offline LLM spend (idempotent by response_id).
        usage_rows = []
        if embed_tokens:
            usage_rows.append(dict(provider="mistral", model=s.mistral_embed_model, purpose="embed",
                                   response_id=f"seed-embed-{_h(''.join(texts))}", input_text=embed_tokens,
                                   cost_usd=cost_usd(s.mistral_embed_model, input_text=embed_tokens)))
        if DATAGEN_USAGE.exists():
            u = json.loads(DATAGEN_USAGE.read_text(encoding="utf-8"))
            if u.get("calls"):
                usage_rows.append(dict(
                    provider="mistral", model=s.mistral_chat_model, purpose="datagen",
                    response_id=f"datagen-{_h(json.dumps(u, sort_keys=True))}",
                    input_text=u.get("prompt_tokens", 0), output_text=u.get("completion_tokens", 0),
                    cost_usd=cost_usd(s.mistral_chat_model, input_text=u.get("prompt_tokens", 0),
                                      output_text=u.get("completion_tokens", 0))))
        if usage_rows:
            await db.execute(insert(UsageEvent).values(usage_rows).on_conflict_do_nothing(
                index_elements=["response_id"]))
        await db.commit()

        n = len((await db.execute(select(Vehicle.id).where(Vehicle.tenant_id == tenant_id))).all())
        n_emb = len((await db.execute(select(Vehicle.id).where(Vehicle.embedding.is_not(None)))).all())
        n_img = len((await db.execute(select(VehicleImage.id))).all())
    await engine.dispose()
    print(f"Seeded tenant '{tenant_cfg['slug']}': {n} vehicles ({n_emb} embedded), {n_img} images")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--fake-embed", action="store_true", help="deterministic vectors, no provider calls (CI)")
    args = ap.parse_args()
    asyncio.run(main(embed=not args.no_embed, fake=args.fake_embed))
