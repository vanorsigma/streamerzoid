from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api import ClientAPI
from openai import AsyncOpenAI
from pydantic_ai import ModelRetry, Tool

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]

EMBED_MODEL = "openai/text-embedding-3-small"
MEMORIES_DB_PATH = ".maki_memories"
COLLECTION_NAME = "memories"
TOOL_MISTAKES_COLLECTION_NAME = "tool_mistakes"
RECALL_K = 5
MAX_MEMORIES = 1000
TTL_DAYS = 90
_MAX_TOOL_NAME_CHARS = 100
_MAX_MISTAKE_CHARS = 500


class MemoryStore:
    def __init__(
        self,
        collection_name: str,
        embed_fn: EmbedFn,
        client_getter: Callable[[], Awaitable[ClientAPI]],
        max_memories: int = MAX_MEMORIES,
        recall_k: int = RECALL_K,
        ttl_days: int = TTL_DAYS,
    ) -> None:
        self._collection_name = collection_name
        self._embed_fn = embed_fn
        self._client_getter = client_getter
        self._max_memories = max_memories
        self._recall_k = recall_k
        self._ttl_days = ttl_days
        self._collection: chromadb.Collection | None = None
        self._lock = asyncio.Lock()

    async def _get_collection(self) -> chromadb.Collection:
        if self._collection is not None:
            return self._collection
        async with self._lock:
            if self._collection is None:
                client = await self._client_getter()
                self._collection = await asyncio.to_thread(
                    client.get_or_create_collection, name=self._collection_name
                )
            return self._collection

    async def has_entries(self) -> bool:
        try:
            collection = await self._get_collection()
            return await asyncio.to_thread(collection.count) > 0
        except Exception:
            import traceback

            traceback.print_exc()
            return False

    async def recall(
        self, query: str, *, where: Mapping[str, Any] | None = None
    ) -> str:
        try:
            collection = await self._get_collection()
            count = await asyncio.to_thread(collection.count)
            if count == 0:
                return ""

            query_emb = (await self._embed_fn([query]))[0]
            async with self._lock:
                results = await asyncio.to_thread(
                    collection.query,
                    query_embeddings=[query_emb],
                    n_results=min(self._recall_k, count),
                    where=dict(where) if where else None,
                )
            if results["documents"] and results["documents"][0]:
                return json.dumps(results["documents"][0])
        except Exception:
            import traceback

            traceback.print_exc()
        return ""

    async def add(
        self,
        content: str,
        metadata: Mapping[str, Any] | None = None,
        *,
        doc_id: str | None = None,
    ) -> bool:
        try:
            collection = await self._get_collection()
            count = await asyncio.to_thread(collection.count)
            if count >= self._max_memories:
                await self._prune_oldest()

            emb = (await self._embed_fn([content]))[0]
            meta = dict(metadata) if metadata else {}
            meta.setdefault("created_at", time.time())

            async with self._lock:
                await asyncio.to_thread(
                    collection.upsert,
                    documents=[content],
                    embeddings=[emb],
                    metadatas=[meta],
                    ids=[doc_id or str(uuid.uuid4())],
                )
            return True
        except Exception:
            import traceback

            traceback.print_exc()
            return False

    async def prune_expired(self) -> None:
        try:
            collection = await self._get_collection()
            cutoff = time.time() - self._ttl_days * 86400
            async with self._lock:
                await asyncio.to_thread(
                    collection.delete,
                    where={"created_at": {"$lt": cutoff}},
                )
        except Exception:
            import traceback

            traceback.print_exc()

    async def _prune_oldest(self) -> None:
        try:
            collection = await self._get_collection()
            all_data = await asyncio.to_thread(collection.get, include=["metadatas"])
            ids = all_data["ids"]
            metadatas = all_data["metadatas"]
            if not ids or metadatas is None:
                return
            paired = sorted(
                zip(ids, metadatas),
                key=lambda x: _meta_created_at(x[1]),
            )
            to_remove = max(0, len(paired) - self._max_memories + 5)
            if to_remove > 0:
                async with self._lock:
                    await asyncio.to_thread(
                        collection.delete,
                        ids=[pid for pid, _ in paired[:to_remove]],
                    )
        except Exception:
            import traceback

            traceback.print_exc()


def _meta_created_at(meta: Mapping[str, Any]) -> float:
    v = meta.get("created_at", 0)
    if isinstance(v, (int, float)):
        return float(v)
    return 0.0


class Memory:
    def __init__(self, openrouter_api_key: str, *, db_path: str | None = None) -> None:
        self._api_key = openrouter_api_key
        self._client: AsyncOpenAI | None = None
        self._db_path = db_path or str(Path(__file__).parent / MEMORIES_DB_PATH)
        self._chroma_client: ClientAPI | None = None
        self._chroma_lock = asyncio.Lock()
        self._store = MemoryStore(COLLECTION_NAME, self._embed, self._get_chroma_client)
        self._tool_mistakes = MemoryStore(
            TOOL_MISTAKES_COLLECTION_NAME, self._embed, self._get_chroma_client
        )

    async def _get_chroma_client(self) -> ClientAPI:
        if self._chroma_client is not None:
            return self._chroma_client
        async with self._chroma_lock:
            if self._chroma_client is None:
                self._chroma_client = await asyncio.to_thread(
                    chromadb.PersistentClient, path=self._db_path
                )
            return self._chroma_client

    def update_api_key(self, api_key: str) -> None:
        cleaned = api_key.strip()
        if cleaned and cleaned != self._api_key:
            self._api_key = cleaned
            self._client = None

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=self._api_key,
            )
        return self._client

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        client = self._get_client()
        resp = await client.embeddings.create(model=EMBED_MODEL, input=texts)
        return [d.embedding for d in resp.data]

    async def recall(self, query: str) -> str:
        return await self._store.recall(query)

    async def add(self, content: str) -> bool:
        return await self._store.add(content)

    async def has_tool_mistakes(self) -> bool:
        return await self._tool_mistakes.has_entries()

    async def add_tool_mistake(
        self, content: str, *, tool_name: str | None = None
    ) -> bool:
        cleaned_content = content.strip()
        if not cleaned_content:
            return False
        cleaned_tool = tool_name.strip() if tool_name else ""
        metadata = {"tool_name": cleaned_tool} if cleaned_tool else None
        doc_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"{cleaned_tool}\0{cleaned_content}")
        )
        stored = await self._tool_mistakes.add(
            cleaned_content, metadata=metadata, doc_id=doc_id
        )
        if stored:
            print(
                f"[MEMORY] Stored tool mistake: {cleaned_content[:120]}"
                f"{'...' if len(cleaned_content) > 120 else ''}"
            )
        return stored

    async def recall_tool_mistakes(
        self, query: str, tool_names: Sequence[str] | None = None
    ) -> str:
        cleaned_names = list(
            dict.fromkeys(name.strip() for name in (tool_names or ()) if name.strip())
        )
        effective_query = query.strip() or " ".join(cleaned_names)
        if not effective_query:
            return ""
        if cleaned_names and not any(
            "*" in name or name.startswith("mcp_") for name in cleaned_names
        ):
            return await self._tool_mistakes.recall(
                effective_query, where={"tool_name": {"$in": cleaned_names}}
            )
        return await self._tool_mistakes.recall(effective_query)

    async def prune_expired(self) -> None:
        await asyncio.gather(
            self._store.prune_expired(),
            self._tool_mistakes.prune_expired(),
        )

    async def remember_memory(self, content: str) -> str:
        """Store an important event, fact, or interaction into long-term memory for future recall.

        Use this sparingly -- only when vanor, a chatter, or the current exchange produced
        something actually worth remembering. Good candidates:
        - A fact about vanor (preferences, opinions, what game they're playing)
        - A recurring joke or nickname that chatters or vanor use
        - A milestone (e.g., "vanor hit 100 viewers", "just raided X")
        - A notable outcome of your own autonomous mischief (title that worked, what you tweeted)
        - Context you had to fight to discover and will likely need again

        Do NOT store trivialities, one-off greetings, or duplicate facts. At most one call per turn.

        Args:
            content: A concise description of what to remember (1-3 sentences in natural language).
        """
        if not await self._store.add(content):
            return "Failed to store memory."
        print(f"[MEMORY] Stored: {content[:120]}{'...' if len(content) > 120 else ''}")
        return f"Memory stored: {content}"

    async def remember_tool_mistake(self, tool_name: str, mistake: str) -> str:
        """Record a soft/logical tool-calling mistake and what to do instead so you avoid it in the future.

        Hard tool errors (validation errors, retries, failures) are learned automatically --
        only call this when a tool returned an unexpected/failed result without raising an error
        (e.g., timeout returned False for a moderator, or a command had an unintended effect).

        Args:
            tool_name: Exact name of the tool that went wrong (max 100 characters).
            mistake: Concise description of what went wrong and how to avoid it next time (max 500 characters).
        """
        cleaned_tool = " ".join(tool_name.split())
        cleaned_mistake = " ".join(mistake.split())
        if not cleaned_tool:
            raise ModelRetry("tool_name cannot be empty")
        if len(cleaned_tool) > _MAX_TOOL_NAME_CHARS:
            raise ModelRetry(f"tool_name exceeds {_MAX_TOOL_NAME_CHARS} characters")
        if not cleaned_mistake:
            raise ModelRetry("mistake cannot be empty")
        if len(cleaned_mistake) > _MAX_MISTAKE_CHARS:
            raise ModelRetry(f"mistake exceeds {_MAX_MISTAKE_CHARS} characters")
        entry = f"Tool '{cleaned_tool}': {cleaned_mistake}"
        if not await self.add_tool_mistake(entry, tool_name=cleaned_tool):
            return f"Failed to store tool mistake for {cleaned_tool}."
        return f"Tool mistake stored: {entry}"

    def get_tools(self) -> list[Tool]:
        return [
            Tool(self.remember_memory, takes_ctx=False),
            Tool(self.remember_tool_mistake, takes_ctx=False),
        ]
