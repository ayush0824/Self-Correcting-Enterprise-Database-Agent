from __future__ import annotations
from typing import Any, Literal
import logging
import os
import json
import re
import sqlite3

from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field


#configuration
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
database_value = os.getenv("DATABASE_PATH", "enterprise.db")
DATABASE_PATH= Path(database_value)

if not DATABASE_PATH.is_absolute():
    DATABASE_PATH= BASE_DIR / DATABASE_PATH
DOCUMENTS_DIR = Path(os.getenv("DOCUMENTS_DIR", BASE_DIR / "documents"))

MAX_RETRIES= 1
MAX_SQL_ROWS=100

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s",)

logger = logging.getLogger("enterprise-data-agent")

#FastAPI

app = FastAPI(title="Enterprise Data Agent", version="1.0.0")

ToolName= Literal["sql", "document_retrieval"]

class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000, description="Natural language Enterprise question to be answered.")


class RetrievedSource(BaseModel): # type: ignore
    document: str
    section: str
    excerpt: str
    score: float

class ValidationResult(BaseModel):
    is_valid: bool
    grounded: bool
    reason: str
  
class AskResponse(BaseModel):
    question: str
    answer: str
    tools_used: list[ToolName]
    generated_sql: str | None = None
    sql_results: list[dict[str, Any]] 
    retrieved_sources: list[RetrievedSource]
    confidence_score: float
    validation_result: ValidationResult
    retry_count: int
    insufficient_evidence: bool


@dataclass
class RouteDecision:
    use_sql: bool
    use_documents: bool
    reason: str

@dataclass
class DocumentChunk:
    document: str
    section: str
    content: str
    
def initialize_demo_database() ->None:
    if DATABASE_PATH.exists():
        return
    
    logger.info("creating demo SQlite db %s", DATABASE_PATH)
    connection = sqlite3.connect(DATABASE_PATH)
    try:
        connection.executescript(
            """
            CREATE TABLE customers(
            customer_id INTEGER PRIMARY KEY,
            name  TEXT NOT NULL,
            email TEXT NOT NULL,
            tier TEXT NOT NULL );

            CREATE TABLE products(
            product_id INTEGER PRIMARY KEY,
            product_name  TEXT NOT NULL,
            category TEXT NOT NULL,
            price REAL NOT NULL );

            CREATE TABLE orders(
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            status  TEXT NOT NULL,
            order_date TEXT NOT NULL,
            total_amount REAL NOT NULL,
            FOREIGN KEY(customer_id) REFERENCES customers (customer_id),
            FOREIGN KEY(product_id) REFERENCES products (product_id));

            CREATE TABLE support_tickets(
            ticket_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            issue_type TEXT NOT NULL,
            priority TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(customer_id ) REFERENCES customers (customer_id));
            """

        )

        connection.executemany(
             """
            INSERT INTO customers(customer_id, name, email, tier)
            VALUES(?,?,?,?)
             """,
            [
              (1,"Alice J", "alice@example.com", "enterprise"),
              (2,"Ramesh M", "ramm@example.com", "standard"),
              (3,"Julia A", "juliaa@example.com", "primium"),
            ],

        )

        connection.executemany(
             """
            INSERT INTO products(product_id,product_name, category, price )
            VALUES(?,?,?,?)
             """,
            [
              (1,"Cloud Analytics", "software", 500.00),
              (2,"Support Plus", "service", 200.00),
              (3,"Data Connector", "software", 120.00),
            ],

        )

        connection.executemany(
             """
            INSERT INTO orders(order_id, customer_id,
            product_id,
            quantity,
            status,
            order_date,
            total_amount)
            VALUES(?,?,?,?,?,?,?)
             """,
            [
              (101, 1,1,2, "completed", "2026-06-01",1000.00),
              (102,2,3,1, "refunded", "2026-06-05",120.00),
              (103,1,2,3, "completed", "2026-06-09",600.00),
              (104,3,1,1, "pending", "2026-06-12",500.00),
            ],

        )
        connection.executemany(
            """
            INSERT INTO support_tickets(
            ticket_id,
            customer_id,
            issue_type,
            priority,
            status,
            created_at
            )
            VALUES(?,?,?,?,?,?)
            """,
            [
              (201, 1, "billing", "high", "open", "2026-06-10"),
              (202,2, "refund", "medium", "resolved", "2026-06-07"),
              (203, 3, "service outage", "critical", "open","2026-06-14"),
            ],
        )

        connection.commit()
      
    finally:
        connection.close()






def initialize_demo_documents() -> None:
    DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)

    documents = {
        "refund_policy.md": """
# Refund Policy

## Standard eligibility
Customers may request a refund within 30 days of the original purchase date.

## Completed orders
Completed orders are eligible only when the product has not been substantially consumed.

## Enterprise customers
Enterprise customers require manager approval when the refund amount exceeds $500.

## Non-refundable cases
Orders older than 30 days and custom implementation fees are not refundable.
""",
        "escalation_policy.md": """
# Escalation Policy

## Critical incidents
Critical service outages must be escalated immediately to the incident commander.

## High-priority tickets
High-priority tickets must be escalated when they remain open for more than 24 hours.

## Billing disputes
Billing disputes exceeding $1,000 require finance-team review.
""",
        "support_guide.md": """
# Support Guide

## Ticket handling
Support engineers should confirm the customer identity and collect reproduction steps.

## Response targets
Critical tickets have a 15-minute initial-response target.
High-priority tickets have a 4-hour initial-response target.
Medium-priority tickets have a 12-hour initial-response target.

## Missing information
When required customer or incident information is missing, request clarification rather than inventing an answer.
""",
    }

    for filename, content in documents.items():
        path = DOCUMENTS_DIR / filename

        if not path.exists():
            path.write_text(content.strip(), encoding="utf-8")



@app.on_event("startup")

def startup_event()->None:
    initialize_demo_database()
    initialize_demo_documents


#schema discovery

def get_database_schema() -> dict[str, list[str]]:
    connection= sqlite3.connect(DATABASE_PATH)
    
    try:
        table_rows= connection.execute(
            """
        SELECT name, 
        FROM sqlite_master WHERE type= 'table' AND name NOT LIKE "sqlite_% ORDER BY name
         """
        ).fetchall()

        schema: dict[str, list[str]] ={}

        for(table_name,) in table_rows:
            columns = connection.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall

            schema[table_name] = [column[1] for column in columns]
        
        return schema
    
    finally:
        connection.close()

#router

def route_question(question: str) -> RouteDecision:
    normalized = question.lower()

    sql_terms = {
        "how many",
        "count",
        "total",
        "average",
        "sum",
        "customer",
        "customers",
        "order",
        "orders",
        "product",
        "products",
        "ticket",
        "tickets",
        "status",
        "revenue",
        "amount",
        "database",
        "highest",
        "lowest",
        "list",
        "show",
    }

    document_terms = {
        "policy",
        "eligible",
        "eligibility",
        "refund rule",
        "approval",
        "escalate",
        "escalation",
        "support guide",
        "response target",
        "allowed",
        "required",
        "requirement",
        "should",
        "within 30 days",
    }

    use_sql = any(term in normalized for term in sql_terms)
    use_documents = any(term in normalized for term in document_terms)

    if not use_sql and not use_documents:
        use_documents = True

    if use_sql and use_documents:
        reason = "The question requires enterprise records and policy evidence."
    elif use_sql:
        reason = "The question primarily asks for structured database information."
    else:
        reason = "The question primarily asks about enterprise documentation."


    return RouteDecision(
        use_sql=use_sql,
        use_documents= use_documents,
        reason=reason,
    )

#sql generation

def generate_sql(question: str, retry_count: int = 0) -> str:
    """
    Deterministic sql generator
    """

    q = question.lower()

    # Mandatory retry test case
    if "invalid sql" in q and retry_count == 0:
        return "SELEC * FORM orders"

    if "how many customers" in q or "count customers" in q:
        return """
        SELECT COUNT(*) AS customer_count
        FROM customers
        """

    if "how many orders" in q or "count orders" in q:
        return """
        SELECT COUNT(*) AS order_count
        FROM orders
        """

    if "how many open tickets" in q or (
        "tickets" in q and "open" in q and "how many" in q
    ):
        return """
        SELECT COUNT(*) AS open_ticket_count
        FROM support_tickets
        WHERE status = 'open'
        """

    if "critical tickets" in q:
        return """
        SELECT
            ticket_id,
            customer_id,
            issue_type,
            priority,
            status,
            created_at
        FROM support_tickets
        WHERE priority = 'critical'
        ORDER BY created_at DESC
        """

    if "high priority" in q or "high-priority" in q:
        return """
        SELECT
            ticket_id,
            customer_id,
            issue_type,
            priority,
            status,
            created_at
        FROM support_tickets
        WHERE priority = 'high'
        ORDER BY created_at DESC
        """

    if "refunded orders" in q or "refund orders" in q:
        return """
        SELECT
            o.order_id,
            c.name AS customer_name,
            o.order_date,
            o.total_amount,
            o.status
        FROM orders AS o
        JOIN customers AS c
            ON c.customer_id = o.customer_id
        WHERE o.status = 'refunded'
        ORDER BY o.order_date DESC
        """

    if "orders for" in q:
        customer_name_match = re.search(
            r"orders for\s+([a-zA-Z ]+)",
            question,
            flags=re.IGNORECASE,
        )

        if customer_name_match:
            customer_name = customer_name_match.group(1).strip()
            escaped_name = customer_name.replace("'", "''")

            return f"""
            SELECT
                o.order_id,
                c.name AS customer_name,
                p.product_name,
                o.quantity,
                o.status,
                o.order_date,
                o.total_amount
            FROM orders AS o
            JOIN customers AS c
                ON c.customer_id = o.customer_id
            JOIN products AS p
                ON p.product_id = o.product_id
            WHERE LOWER(c.name) = LOWER('{escaped_name}')
            ORDER BY o.order_date DESC
            """

    if "total revenue" in q or "total sales" in q:
        return """
        SELECT
            ROUND(SUM(total_amount), 2) AS total_revenue
        FROM orders
        WHERE status = 'completed'
        """

    if "highest order" in q or "largest order" in q:
        return """
        SELECT
            o.order_id,
            c.name AS customer_name,
            o.total_amount,
            o.status,
            o.order_date
        FROM orders AS o
        JOIN customers AS c
            ON c.customer_id = o.customer_id
        ORDER BY o.total_amount DESC
        LIMIT 1
        """

    if "customers" in q:
        return """
        SELECT
            customer_id,
            name,
            email,
            tier
        FROM customers
        ORDER BY customer_id
        LIMIT 100
        """

    if "products" in q:
        return """
        SELECT
            product_id,
            product_name,
            category,
            price
        FROM products
        ORDER BY product_id
        LIMIT 100
        """

    if "tickets" in q:
        return """
        SELECT
            ticket_id,
            customer_id,
            issue_type,
            priority,
            status,
            created_at
        FROM support_tickets
        ORDER BY created_at DESC
        LIMIT 100
        """

    return """
    SELECT
        o.order_id,
        c.name AS customer_name,
        p.product_name,
        o.quantity,
        o.status,
        o.order_date,
        o.total_amount
    FROM orders AS o
    JOIN customers AS c
        ON c.customer_id = o.customer_id
    JOIN products AS p
        ON p.product_id = o.product_id
    ORDER BY o.order_date DESC
    LIMIT 100
    """


# ---------------------------------------------------------------------------
# SQL safety and execution
# ---------------------------------------------------------------------------

FORBIDDEN_SQL_KEYWORDS = {
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "create",
    "replace",
    "truncate",
    "attach",
    "detach",
    "vacuum",
    "reindex",
    "pragma",
}

def validate_read_only_sql(sql:str) ->tuple[bool, str]:
    cleaned = sql.strip()

    if not cleaned:
        return False, "SQL is empty."

    normalized = re.sub(r"\s+", " ", cleaned).lower()

    if not (normalized.startswith("select") or normalized.startswith("with")):
        return False, "Only SELECT or read CTE queries are allowed"
    
    without_trailing_semicolon = cleaned.rstrip(";").strip()

    if ";" in without_trailing_semicolon:
        return False, "Multiple sql queries are not permitted"
    
    for keyword in FORBIDDEN_SQL_KEYWORDS:
        if re.search(rf"\b{re.escape(keyword)}\b", normalized):
            return False, f"Forbidden sql keyword found: {keyword}"
        return True, "SQl passed"


def execute_read_only_sql(sql:str) -> list[dict[str, Any]]:
  is_safe, reason = validate_read_only_sql(sql)

  if not is_safe:
    raise ValueError(reason)
  
  if not DATABASE_PATH.exists():
      raise FileNotFoundError(
          f"Database does not exists:{DATABASE_PATH}"
      )
  
  database_uri = DATABASE_PATH.as_uri()+ "?mode=ro"
  connection = sqlite3.connect(
      database_uri,
      uri=True,
      timeout=5,
  )

  connection.row_factory=sqlite3.Row

  try:
      cursor= connection.execute(sql)
      rows= cursor.fetchmany(MAX_SQL_ROWS)
      return [dict(row) for row in rows]
  finally:
      connection.close()


#document load and retrieve

def split_document_into_chunks(
        document_name:str,
        text:str,
)->list[DocumentChunk]:
    chunks: list[DocumentChunk]=[]
    current_section= "General"
    current_lines: list[str]=[]

    def flush_chunk()->None:
        nonlocal current_lines

        content = "\n".join(current_lines).strip()

        if content:
            chunks.append(
                DocumentChunk(
                    document=document_name,
                    section=current_section,
                    content=content,
                )
            )
        
        current_lines =[]

    
    for raw_line in text.splitlines():
        line= raw_line.strip()

        if line.startswith("#"):
            flush_chunk()
            current_section=line.lstrip("#").strip() or "General"
        
        elif line:
            current_lines.append(line)
        
    flush_chunk()
    return chunks

def load_document_chunks()->list[DocumentChunk]:
    chunks: list[DocumentChunk]= []

    
    if not DOCUMENTS_DIR.exists():
        return chunks
    for path in DOCUMENTS_DIR.glob("*"):
        if path.suffix.lower() not in {".md", ".txt"}:
            continue
        
        text = path.read_text(
            encoding="utf-8",
            errors="ignore",
        )

        chunks.extend(
            split_document_into_chunks(
                document_name=path.name,
                text=text,
            )
        )

    return chunks
    
STOP_WORDS={
    
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "what",
    "when",
    "which",
    "who",
    "with",
}

def tokenize(text:str) ->set[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return {
        token
        for token in tokens
        if token not in STOP_WORDS and len(token) >1
    }

def retrieve_documents(
        question: str,
        limit: int=4,
)->list[RetrievedSource]:
    query_tokens= tokenize(question)

    if not query_tokens:
        return []
    
    scored_chunks: list[tuple[float, DocumentChunk]]=[]

    for chunk in load_document_chunks():
        chunk_tokens= tokenize(
            f"{chunk.document} {chunk.section}{chunk.content}"
        )

        overlap=query_tokens.intersection(chunk_tokens)

        if not overlap:
            continue
        
        coverage= len(overlap) /max(len(query_tokens), 1)
        density = len(overlap)/max(len(chunk_tokens),1)

        phrase_bonus= 0.0
        normalized_question =question.lower()
        normalized_content= chunk.content.lower()

        important_phrases=[
            "refund",
            "critical",
            "high priority",
            "30 days",
            "approval",
            "escalat",
            "response target",
        ]

        for phrase in important_phrases:
            if phrase in normalized_question and phrase in normalized_content:
                phrase_bonus+=0.15

        score =min(
            1.0,
            (coverage*0.75)+ (density*.25)+ phrase_bonus,
        )

        scored_chunks.append((score, chunk))

    scored_chunks.sort(
        key=lambda item:item[0],
        reverse=True,
    )


    return [
        RetrievedSource(document= chunk.document,
                        section= chunk.section,
                        excerpt= chunk.content[:600],
                        score=round(score,3),)

        for score, chunk in scored_chunks[:limit]
        if score>=0.08
    ]


#Answer generate

def format_sql_evidence(
        sql_results: list[dict[str, Any]],
) -> str:
    if not sql_results:
        return "no match records"
    
    if len(sql_results)==1:
        row= sql_results[0]

        if len(row)==1:
            key, value= next(iter(row.items()))
            readable_key = key.replace("_", "")
            return f"The database shows {readable_key}: {value}."
    
    serialized= json.dumps(
        sql_results[:10],
        indent=2,
        default=str,
    )

    return f"Database results:\n{serialized}"


def format_document_evidence(
        sources: list[RetrievedSource],
)->str:
    if not sources:
        return "No relevant policy passage was found."
    
    lines: list[str]= []
    for index, source in enumerate(sources, start=1):
        lines.append(
            f"[{index}] {source.document},"
            f"{source.section}:{source.excerpt}"
        )
    
    return "\n".join(lines)

def generate_answer(
        question: str,
        sql_results: list[dict[str, Any]],
        sources:list[RetrievedSource],
)->str:
    evidence_parts: list[str]=[]

    if sql_results:
        evidence_parts.append(format_sql_evidence(sql_results))

    if sources:
        evidence_parts.append(format_document_evidence(sources))
    
    if not evidence_parts:
        return(
            "There is insufficent evidence in db"
            "and enterprise documents to answer this question"

        )
    if sql_results and sources:
        return (
            f"{format_sql_evidence(sql_results)}\n\n"
            f"Relevant policy evidence:\n"
            f"{format_document_evidence(sources)}"
        )
    
    return evidence_parts[0]

#validation

def validate_results(
        
        route: RouteDecision,
        generated_sql: str | None,
        sql_error: str | None,
        sql_results:  list[dict[str,Any]],
        sources: list[RetrievedSource],
        answer: str,
) -> ValidationResult:
    if route.use_sql:
        if generate_sql is None:
            return ValidationResult(
                is_valid= False,
                grounded= False,
                reason= "Sql was required but no sql query was generated",
            )
        
        sql_is_safe, sql_reason= validate_read_only_sql(generated_sql)

        if not sql_is_safe:
            return ValidationResult(
                is_valid= False,
                grounded= False,
                reason= sql_reason
            )
        
        if sql_error:
            return ValidationResult(
                is_valid= False,
                grounded= False,
                reason=f"SQL execution failed: {sql_error}",
            )
        
    if route.use_documents and not sources:
            return ValidationResult(
                is_valid= False,
                grounded= False,
                reason= "Document evidence was required but no relevanr passage was found",
            )
    
    has_evidence= bool(sql_results or sources)
    if not has_evidence:
        return ValidationResult(
            is_valid= True,
            grounded= False,
            reason=(
              "execution completed, but available sources contained" 
              "insufficent evidence" 
            ),
        )
    
    if not answer.strip():
        return ValidationResult(
            is_valid= False,
            grounded= False,
            reason= "The generated answer was empty",
        )

    return ValidationResult(
        is_valid= True,
        grounded= True,
        reason= "The answer is supported by the executed tools and retreived evidence",
    )

def calculate_confidence(
        validation: ValidationResult,
        sql_results: list[dict[str,Any]],
        sources: list[RetrievedSource],
)-> float:
    if not validation.is_valid:
        return 0.15
    
    if not validation.grounded:
        return 0.25
    
    confidence= 0.55

    if sql_results:
        confidence+=0.20
    
    if sources:
        confidence+=min(0.20, sum(source.score for source in sources)/ max(len(sources), 1),)

    return round(min(confidence, 0.95),2)

#Agent workflow
def run_agent(
    question: str,
    retry_count: int,
) -> AskResponse:
    logger.info(
        "Starting agent execution. retry_count=%d question=%s",
        retry_count,
        question,
    )

    route = route_question(question)

    tools_used: list[ToolName] = []
    generated_sql: str | None = None
    sql_results: list[dict[str, Any]] = []
    retrieved_sources: list[RetrievedSource] = []
    sql_error: str | None = None

    if route.use_sql:
        tools_used.append("sql")
        generated_sql = generate_sql(
            question=question,
            retry_count=retry_count,
        )

        try:
            sql_results = execute_read_only_sql(generated_sql)
        except Exception as exc:
            sql_error = str(exc)
            logger.warning(
                "SQL execution failed on attempt %d: %s",
                retry_count,
                sql_error,
            )

    if route.use_documents:
        tools_used.append("document_retrieval")
        retrieved_sources = retrieve_documents(question)

    answer = generate_answer(
        question=question,
        sql_results=sql_results,
        sources=retrieved_sources,
    )

    validation = validate_results(
        route=route,
        generated_sql=generated_sql,
        sql_error=sql_error,
        sql_results=sql_results,
        sources=retrieved_sources,
        answer=answer,
    )

    insufficient_evidence = not bool(
        sql_results or retrieved_sources
    )

    confidence = calculate_confidence(
        validation=validation,
        sql_results=sql_results,
        sources=retrieved_sources,
    )

    return AskResponse(
        question=question,
        answer=answer,
        tools_used=tools_used,
        generated_sql=generated_sql,
        sql_results=sql_results,
        retrieved_sources=retrieved_sources,
        confidence_score=confidence,
        validation_result=validation,
        retry_count=retry_count,
        insufficient_evidence=insufficient_evidence,
    )


def execute_self_correcting_workflow(
    question: str,
) -> AskResponse:
    result = run_agent(
        question=question,
        retry_count=0,
    )

    if result.validation_result.is_valid:
        return result

    logger.info(
        "Initial result failed validation. Retrying once. Reason: %s",
        result.validation_result.reason,
    )

    retry_result = run_agent(
        question=question,
        retry_count=1,
    )

    return retry_result


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "healthy",
        "database": str(DATABASE_PATH),
        "documents_directory": str(DOCUMENTS_DIR),
    }


@app.get("/schema")
def database_schema() -> dict[str, list[str]]:
    return get_database_schema()


@app.post("/ask", response_model=AskResponse)
def ask(request: AskRequest) -> AskResponse:
    try:
        return execute_self_correcting_workflow(
            question=request.question.strip(),
        )

    except Exception as exc:
        logger.exception("Agent execution failed")

        raise HTTPException(
            status_code=500,
            detail=f"Agent execution failed: {exc}",
        ) from exc      
