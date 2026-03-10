"""
Knowledge Graph Builder — Neo4j integration.

This separates Atlas from a simple RAG system.

Graph nodes: Person, Repository, Service, Decision, Incident, Ticket, PR, Document
Graph edges: authored, reviewed, closes, modifies, references, supersedes, depends_on,
             caused, resolved, participated_in

When someone asks "who knows the most about the payments service" — that's a graph
traversal problem, not a vector similarity problem.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.core.database import get_neo4j
from src.core.logging import get_logger
from src.core.models import (
    GraphEdge,
    GraphNode,
    SourceDocument,
    SourceType,
)

logger = get_logger(__name__)


class KnowledgeGraphBuilder:
    """Builds and queries the Neo4j knowledge graph."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self.database = f"atlas_{tenant_id}"  # Separate DB per tenant

    async def ensure_schema(self) -> None:
        """Create indexes and constraints in Neo4j."""
        driver = await get_neo4j()

        constraints = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (p:Person) REQUIRE p.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (r:Repository) REQUIRE r.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (s:Service) REQUIRE s.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (pr:PR) REQUIRE pr.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (t:Ticket) REQUIRE t.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (st:SlackThread) REQUIRE st.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (i:Incident) REQUIRE i.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (dec:Decision) REQUIRE dec.id IS UNIQUE",
        ]

        async with driver.session() as session:
            for constraint in constraints:
                try:
                    await session.run(constraint)
                except Exception as e:
                    # Constraint may already exist — that's fine
                    logger.debug("Constraint creation note", detail=str(e))

        logger.info("Knowledge graph schema ensured", tenant=self.tenant_id)

    # ── Ingest Documents into Graph ──────────────────────────────────────

    async def ingest_document(self, doc: SourceDocument) -> None:
        """
        Add a SourceDocument and its relationships to the knowledge graph.

        Dispatches to type-specific ingestion logic.
        """
        driver = await get_neo4j()
        async with driver.session() as session:
            if doc.source_type == SourceType.GITHUB_PR:
                await self._ingest_pr(session, doc)
            elif doc.source_type in (SourceType.JIRA_TICKET, SourceType.JIRA_EPIC):
                await self._ingest_ticket(session, doc)
            elif doc.source_type in (SourceType.SLACK_THREAD, SourceType.SLACK_MESSAGE):
                await self._ingest_slack(session, doc)
            elif doc.source_type in (SourceType.DOCUMENT, SourceType.CONFLUENCE_PAGE):
                await self._ingest_doc(session, doc)
            else:
                logger.debug("No graph ingestion for type", source_type=doc.source_type)

    async def _ingest_pr(self, session: Any, doc: SourceDocument) -> None:
        """Add a PR node and its relationships."""
        meta = doc.metadata

        # Create/merge PR node
        await session.run(
            """
            MERGE (pr:PR {id: $id})
            SET pr.title = $title,
                pr.source_url = $url,
                pr.created_at = datetime($created_at),
                pr.state = $state,
                pr.merged = $merged,
                pr.repo = $repo,
                pr.tenant_id = $tenant_id
            """,
            id=doc.source_id,
            title=doc.title,
            url=doc.source_url,
            created_at=doc.created_at.isoformat(),
            state=meta.get("state", "unknown"),
            merged=meta.get("merged", False),
            repo=doc.source_id.split("#")[0] if "#" in doc.source_id else "",
            tenant_id=self.tenant_id,
        )

        # Author relationship
        if doc.author:
            await session.run(
                """
                MERGE (p:Person {id: $author_id})
                SET p.username = $author_id, p.tenant_id = $tenant_id
                MERGE (pr:PR {id: $pr_id})
                MERGE (p)-[:AUTHORED]->(pr)
                """,
                author_id=doc.author,
                pr_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Reviewer relationships
        for reviewer in meta.get("reviewers", []):
            await session.run(
                """
                MERGE (p:Person {id: $reviewer_id})
                SET p.username = $reviewer_id, p.tenant_id = $tenant_id
                MERGE (pr:PR {id: $pr_id})
                MERGE (p)-[:REVIEWED]->(pr)
                """,
                reviewer_id=reviewer,
                pr_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Merged by
        merged_by = meta.get("merged_by")
        if merged_by:
            await session.run(
                """
                MERGE (p:Person {id: $person_id})
                SET p.tenant_id = $tenant_id
                MERGE (pr:PR {id: $pr_id})
                MERGE (p)-[:MERGED]->(pr)
                """,
                person_id=merged_by,
                pr_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Repository relationship
        repo_name = doc.source_id.split("#")[0] if "#" in doc.source_id else ""
        if repo_name:
            await session.run(
                """
                MERGE (r:Repository {id: $repo_id})
                SET r.name = $repo_id, r.tenant_id = $tenant_id
                MERGE (pr:PR {id: $pr_id})
                MERGE (pr)-[:BELONGS_TO]->(r)
                """,
                repo_id=repo_name,
                pr_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Linked ticket relationships
        for ref in doc.linked_entities:
            if ref.entity_type == "ticket":
                await session.run(
                    """
                    MERGE (t:Ticket {id: $ticket_id})
                    SET t.tenant_id = $tenant_id
                    MERGE (pr:PR {id: $pr_id})
                    MERGE (pr)-[:CLOSES]->(t)
                    """,
                    ticket_id=ref.entity_id,
                    pr_id=doc.source_id,
                    tenant_id=self.tenant_id,
                )

    async def _ingest_ticket(self, session: Any, doc: SourceDocument) -> None:
        """Add a Ticket node and its relationships."""
        meta = doc.metadata

        await session.run(
            """
            MERGE (t:Ticket {id: $id})
            SET t.title = $title,
                t.source_url = $url,
                t.created_at = datetime($created_at),
                t.status = $status,
                t.issue_type = $issue_type,
                t.priority = $priority,
                t.tenant_id = $tenant_id
            """,
            id=doc.source_id,
            title=doc.title,
            url=doc.source_url,
            created_at=doc.created_at.isoformat(),
            status=meta.get("status", "unknown"),
            issue_type=meta.get("issue_type", ""),
            priority=meta.get("priority", ""),
            tenant_id=self.tenant_id,
        )

        # Reporter
        if doc.author:
            await session.run(
                """
                MERGE (p:Person {id: $person_id})
                SET p.tenant_id = $tenant_id
                MERGE (t:Ticket {id: $ticket_id})
                MERGE (p)-[:CREATED]->(t)
                """,
                person_id=doc.author,
                ticket_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Assignee
        assignee = meta.get("assignee")
        if assignee and assignee != "Unassigned":
            await session.run(
                """
                MERGE (p:Person {id: $person_id})
                SET p.tenant_id = $tenant_id
                MERGE (t:Ticket {id: $ticket_id})
                MERGE (p)-[:ASSIGNED_TO]->(t)
                """,
                person_id=assignee,
                ticket_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Linked tickets
        for ref in doc.linked_entities:
            if ref.entity_type == "ticket":
                await session.run(
                    """
                    MERGE (t1:Ticket {id: $from_id})
                    MERGE (t2:Ticket {id: $to_id})
                    MERGE (t1)-[:RELATED_TO]->(t2)
                    """,
                    from_id=doc.source_id,
                    to_id=ref.entity_id,
                )

    async def _ingest_slack(self, session: Any, doc: SourceDocument) -> None:
        """Add a SlackThread node and relationships."""
        meta = doc.metadata

        await session.run(
            """
            MERGE (st:SlackThread {id: $id})
            SET st.title = $title,
                st.channel = $channel,
                st.created_at = datetime($created_at),
                st.is_decision = $is_decision,
                st.is_incident = $is_incident,
                st.tenant_id = $tenant_id
            """,
            id=doc.source_id,
            title=doc.title[:200],
            channel=meta.get("channel_name", ""),
            created_at=doc.created_at.isoformat(),
            is_decision=meta.get("is_decision_thread", False),
            is_incident=meta.get("is_incident_thread", False),
            tenant_id=self.tenant_id,
        )

        # Participants
        for participant in meta.get("participants", []):
            await session.run(
                """
                MERGE (p:Person {id: $person_id})
                SET p.tenant_id = $tenant_id
                MERGE (st:SlackThread {id: $thread_id})
                MERGE (p)-[:PARTICIPATED_IN]->(st)
                """,
                person_id=participant,
                thread_id=doc.source_id,
                tenant_id=self.tenant_id,
            )

        # Cross-references to PRs and tickets
        for ref in doc.linked_entities:
            if ref.entity_type in ("pr", "pr_or_issue"):
                await session.run(
                    """
                    MERGE (st:SlackThread {id: $thread_id})
                    MERGE (pr:PR {id: $pr_id})
                    MERGE (st)-[:REFERENCES]->(pr)
                    """,
                    thread_id=doc.source_id,
                    pr_id=ref.entity_id,
                )
            elif ref.entity_type == "ticket":
                await session.run(
                    """
                    MERGE (st:SlackThread {id: $thread_id})
                    MERGE (t:Ticket {id: $ticket_id})
                    MERGE (st)-[:REFERENCES]->(t)
                    """,
                    thread_id=doc.source_id,
                    ticket_id=ref.entity_id,
                )

    async def _ingest_doc(self, session: Any, doc: SourceDocument) -> None:
        """Add a Document node."""
        await session.run(
            """
            MERGE (d:Document {id: $id})
            SET d.title = $title,
                d.source_url = $url,
                d.created_at = datetime($created_at),
                d.repo = $repo,
                d.tenant_id = $tenant_id
            """,
            id=doc.source_id,
            title=doc.title,
            url=doc.source_url,
            created_at=doc.created_at.isoformat(),
            repo=doc.metadata.get("repo", ""),
            tenant_id=self.tenant_id,
        )

        # Link to repository
        repo = doc.metadata.get("repo")
        if repo:
            await session.run(
                """
                MERGE (d:Document {id: $doc_id})
                MERGE (r:Repository {id: $repo_id})
                MERGE (d)-[:DESCRIBES]->(r)
                """,
                doc_id=doc.source_id,
                repo_id=repo,
            )

    # ── Graph Queries ────────────────────────────────────────────────────

    async def find_experts(self, topic: str, limit: int = 5) -> list[dict[str, Any]]:
        """
        Find people with the most expertise on a topic.
        Traverses: authored PRs, reviewed PRs, participated in threads, assigned tickets.
        """
        driver = await get_neo4j()
        async with driver.session() as session:
            result = await session.run(
                """
                MATCH (p:Person {tenant_id: $tenant_id})
                WHERE p.id IS NOT NULL
                OPTIONAL MATCH (p)-[:AUTHORED]->(pr:PR)
                WHERE pr.title CONTAINS $topic OR pr.repo CONTAINS $topic
                WITH p, count(pr) AS authored_prs
                OPTIONAL MATCH (p)-[:REVIEWED]->(pr2:PR)
                WHERE pr2.title CONTAINS $topic OR pr2.repo CONTAINS $topic
                WITH p, authored_prs, count(pr2) AS reviewed_prs
                OPTIONAL MATCH (p)-[:PARTICIPATED_IN]->(st:SlackThread)
                WHERE st.title CONTAINS $topic
                WITH p, authored_prs, reviewed_prs, count(st) AS slack_threads
                WITH p,
                     authored_prs * 3 + reviewed_prs * 2 + slack_threads AS score
                WHERE score > 0
                RETURN p.id AS person, score,
                       authored_prs, reviewed_prs, slack_threads
                ORDER BY score DESC
                LIMIT $limit
                """,
                tenant_id=self.tenant_id,
                topic=topic,
                limit=limit,
            )
            return [dict(record) async for record in result]

    async def find_decision_chain(
        self, entity_id: str
    ) -> list[dict[str, Any]]:
        """
        Trace the decision chain for an entity.
        Follows: Ticket → PR → SlackThread → Decision relationships.
        """
        driver = await get_neo4j()
        async with driver.session() as session:
            result = await session.run(
                """
                MATCH path = (start)-[*1..4]-(related)
                WHERE (start.id = $entity_id OR start.title CONTAINS $entity_id)
                  AND start.tenant_id = $tenant_id
                RETURN DISTINCT
                    labels(related)[0] AS type,
                    related.id AS id,
                    related.title AS title,
                    related.created_at AS created_at,
                    related.source_url AS url,
                    length(path) AS distance
                ORDER BY related.created_at DESC
                LIMIT 20
                """,
                entity_id=entity_id,
                tenant_id=self.tenant_id,
            )
            return [dict(record) async for record in result]

    async def find_related_content(
        self, source_id: str, max_depth: int = 2
    ) -> list[dict[str, Any]]:
        """Find all content related to a given source within N hops."""
        driver = await get_neo4j()
        async with driver.session() as session:
            result = await session.run(
                f"""
                MATCH (start {{id: $source_id, tenant_id: $tenant_id}})
                MATCH path = (start)-[*1..{max_depth}]-(related)
                WHERE related.tenant_id = $tenant_id
                RETURN DISTINCT
                    labels(related)[0] AS type,
                    related.id AS id,
                    related.title AS title,
                    type(last(relationships(path))) AS relationship
                LIMIT 50
                """,
                source_id=source_id,
                tenant_id=self.tenant_id,
            )
            return [dict(record) async for record in result]

    async def get_service_overview(self, service_or_repo: str) -> dict[str, Any]:
        """Get a full overview of a service/repo from the graph."""
        driver = await get_neo4j()
        async with driver.session() as session:
            # Recent PRs
            prs_result = await session.run(
                """
                MATCH (pr:PR)-[:BELONGS_TO]->(r:Repository {id: $repo_id})
                WHERE r.tenant_id = $tenant_id
                RETURN pr.id AS id, pr.title AS title, pr.created_at AS created_at
                ORDER BY pr.created_at DESC
                LIMIT 10
                """,
                repo_id=service_or_repo,
                tenant_id=self.tenant_id,
            )
            recent_prs = [dict(r) async for r in prs_result]

            # Top contributors
            contributors_result = await session.run(
                """
                MATCH (p:Person)-[:AUTHORED]->(pr:PR)-[:BELONGS_TO]->(r:Repository {id: $repo_id})
                WHERE r.tenant_id = $tenant_id
                RETURN p.id AS person, count(pr) AS pr_count
                ORDER BY pr_count DESC
                LIMIT 5
                """,
                repo_id=service_or_repo,
                tenant_id=self.tenant_id,
            )
            contributors = [dict(r) async for r in contributors_result]

            # Related docs
            docs_result = await session.run(
                """
                MATCH (d:Document)-[:DESCRIBES]->(r:Repository {id: $repo_id})
                WHERE r.tenant_id = $tenant_id
                RETURN d.id AS id, d.title AS title
                """,
                repo_id=service_or_repo,
                tenant_id=self.tenant_id,
            )
            docs = [dict(r) async for r in docs_result]

            return {
                "repository": service_or_repo,
                "recent_prs": recent_prs,
                "top_contributors": contributors,
                "documentation": docs,
            }
