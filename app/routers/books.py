"""
routers/books.py — Routes Mode 1 : gestion des livres et fiches de lecture.

Routes :
    GET  /books                     → liste (+ query params: q, type, status, sort)
    GET  /books/new                 → formulaire de création
    POST /books                     → enregistrement d'un nouveau livre
    GET  /books/{id}                → fiche détaillée
    POST /books/{id}/notes          → mise à jour des notes brutes
    POST /books/{id}/generate       → génération de la fiche IA
    GET  /books/{id}/edit           → formulaire d'édition
    POST /books/{id}/edit           → mise à jour complète
    POST /books/{id}/delete         → suppression

Paramètres de recherche/filtre/tri sur GET /books :
    q      : recherche texte sur titre + auteur + publisher + tags
    type   : roman | essai_philo | essai_politique | socio
    status : en_cours | terminé
    sort   : title | author | created_at | year | rating (préfixe '-' pour DESC)
"""

import json
import traceback
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Book
from app.services.ai_books import generate_book_summary

router = APIRouter(prefix="/books", tags=["books"])

# ─── Référentiels (utilisés dans les formulaires) ─────────────────────────────
BOOK_TYPES = [
    ("roman",           "Roman"),
    ("essai_philo",     "Essai philosophique"),
    ("essai_politique", "Essai politique"),
    ("socio",           "Sociologie"),
]
BOOK_STATUSES = [
    ("en_cours", "En cours"),
    ("terminé",  "Terminé"),
]
SORT_OPTIONS = [
    ("created_at_desc", "Date d'ajout (récent)"),
    ("created_at_asc",  "Date d'ajout (ancien)"),
    ("title_asc",       "Titre A→Z"),
    ("title_desc",      "Titre Z→A"),
    ("author_asc",      "Auteur A→Z"),
    ("year_desc",       "Année (récent)"),
    ("year_asc",        "Année (ancien)"),
    ("rating_desc",     "Note (meilleure)"),
]


# ─── Liste des livres ─────────────────────────────────────────────────────────

@router.get("", response_class=HTMLResponse)
async def list_books(
    request: Request,
    db: Session = Depends(get_db),
    q:      Optional[str] = Query(None, description="Recherche texte"),
    type:   Optional[str] = Query(None, description="Filtre par type"),
    status: Optional[str] = Query(None, description="Filtre par statut"),
    sort:   Optional[str] = Query("created_at_desc", description="Tri"),
):
    query = db.query(Book)

    # ── Recherche texte ───────────────────────────────────────────────────────
    if q:
        term = f"%{q.lower()}%"
        query = query.filter(
            or_(
                Book.title.ilike(term),
                Book.author.ilike(term),
                Book.publisher.ilike(term),
                Book.tags.ilike(term),        # recherche brute dans le JSON stringifié
                Book.user_notes.ilike(term),
            )
        )

    # ── Filtres ────────────────────────────────────────────────────────────────
    if type and type in [t[0] for t in BOOK_TYPES]:
        query = query.filter(Book.type == type)
    if status and status in [s[0] for s in BOOK_STATUSES]:
        query = query.filter(Book.status == status)

    # ── Tri ────────────────────────────────────────────────────────────────────
    sort_map = {
        "created_at_desc": Book.created_at.desc(),
        "created_at_asc":  Book.created_at.asc(),
        "title_asc":       Book.title.asc(),
        "title_desc":      Book.title.desc(),
        "author_asc":      Book.author.asc(),
        "year_desc":       Book.year.desc(),
        "year_asc":        Book.year.asc(),
        "rating_desc":     Book.rating.desc(),
    }
    order_clause = sort_map.get(sort, Book.created_at.desc())
    books = query.order_by(order_clause).all()

    return request.app.state.templates.TemplateResponse(
        "books/list.html",
        {
            "request":      request,
            "books":        books,
            "q":            q or "",
            "filter_type":  type or "",
            "filter_status":status or "",
            "sort":         sort or "created_at_desc",
            "book_types":   BOOK_TYPES,
            "book_statuses":BOOK_STATUSES,
            "sort_options": SORT_OPTIONS,
        },
    )


# ─── Formulaire de création ───────────────────────────────────────────────────

@router.get("/new", response_class=HTMLResponse)
async def new_book_form(request: Request):
    return request.app.state.templates.TemplateResponse(
        "books/new.html",
        {
            "request":       request,
            "book_types":    BOOK_TYPES,
            "book_statuses": BOOK_STATUSES,
        },
    )


# ─── Enregistrement d'un nouveau livre ───────────────────────────────────────

@router.post("", response_class=RedirectResponse)
async def create_book(
    request: Request,
    title:    str          = Form(...),
    author:   str          = Form(...),
    type:     str          = Form(...),
    status:   str          = Form(...),
    publisher:str          = Form(""),
    year:     Optional[str]= Form(None),
    rating:   Optional[str]= Form(None),
    tags_raw: str          = Form(""),          # tags séparés par virgules
    date_started:  str     = Form(""),
    date_finished: str     = Form(""),
    cover_url:     str     = Form(""),
    db: Session = Depends(get_db),
):
    tags_list = _parse_tags(tags_raw)
    book = Book(
        title         = title.strip(),
        author        = author.strip(),
        type          = type,
        status        = status,
        publisher     = publisher.strip() or None,
        year          = int(year) if year and year.strip().isdigit() else None,
        rating        = int(rating) if rating and rating.strip().isdigit() else None,
        tags          = json.dumps(tags_list, ensure_ascii=False),
        date_started  = date_started.strip() or None,
        date_finished = date_finished.strip() or None,
        cover_url     = cover_url.strip() or None,
    )
    db.add(book)
    db.commit()
    db.refresh(book)
    return RedirectResponse(url=f"/books/{book.id}", status_code=303)


# ─── Fiche détaillée ──────────────────────────────────────────────────────────

@router.get("/{book_id}", response_class=HTMLResponse)
async def book_detail(request: Request, book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")
    return request.app.state.templates.TemplateResponse(
        "books/detail.html",
        {"request": request, "book": book},
    )


# ─── Mise à jour des notes brutes ─────────────────────────────────────────────

@router.post("/{book_id}/notes", response_class=RedirectResponse)
async def update_notes(
    book_id: int,
    notes:   str = Form(""),
    db: Session  = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")
    book.user_notes = notes.strip() or None
    db.commit()
    return RedirectResponse(url=f"/books/{book_id}?flash=notes_saved", status_code=303)


# ─── Génération de la fiche IA ────────────────────────────────────────────────

@router.post("/{book_id}/generate", response_class=RedirectResponse)
async def generate_fiche(
    request: Request,
    book_id: int,
    db: Session = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")

    try:
        result = generate_book_summary(book)
    except Exception as e:
        error_detail = traceback.format_exc()
        return request.app.state.templates.TemplateResponse(
            "books/detail.html",
            {
                "request":      request,
                "book":         book,
                "error":        f"Erreur lors de la génération IA : {e}",
                "error_detail": error_detail,
            },
            status_code=500,
        )

    def _to_str(val) -> str:
        if isinstance(val, list):
            return "\n".join(str(v) for v in val)
        return str(val) if val is not None else ""

    book.ai_summary         = _to_str(result.get("summary"))
    book.ai_concepts        = _to_str(result.get("concepts"))
    book.ai_quotes          = _to_str(result.get("quotes"))
    book.ai_links_to_themes = _to_str(result.get("links_to_themes"))
    book.ai_usage_ideas     = _to_str(result.get("usage_ideas"))
    db.commit()

    return RedirectResponse(url=f"/books/{book_id}?flash=fiche_generated", status_code=303)


# ─── Formulaire d'édition ────────────────────────────────────────────────────

@router.get("/{book_id}/edit", response_class=HTMLResponse)
async def edit_book_form(request: Request, book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")
    return request.app.state.templates.TemplateResponse(
        "books/edit.html",
        {
            "request":       request,
            "book":          book,
            "book_types":    BOOK_TYPES,
            "book_statuses": BOOK_STATUSES,
        },
    )


@router.post("/{book_id}/edit", response_class=RedirectResponse)
async def update_book(
    book_id:  int,
    title:    str          = Form(...),
    author:   str          = Form(...),
    type:     str          = Form(...),
    status:   str          = Form(...),
    publisher:str          = Form(""),
    year:     Optional[str]= Form(None),
    rating:   Optional[str]= Form(None),
    tags_raw: str          = Form(""),
    date_started:  str     = Form(""),
    date_finished: str     = Form(""),
    cover_url:     str     = Form(""),
    db: Session = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")

    book.title         = title.strip()
    book.author        = author.strip()
    book.type          = type
    book.status        = status
    book.publisher     = publisher.strip() or None
    book.year          = int(year)   if year   and year.strip().isdigit()   else None
    book.rating        = int(rating) if rating and rating.strip().isdigit() else None
    book.tags          = json.dumps(_parse_tags(tags_raw), ensure_ascii=False)
    book.date_started  = date_started.strip()  or None
    book.date_finished = date_finished.strip() or None
    book.cover_url     = cover_url.strip()     or None

    db.commit()
    return RedirectResponse(url=f"/books/{book_id}?flash=book_updated", status_code=303)


# ─── Suppression ──────────────────────────────────────────────────────────────

@router.post("/{book_id}/delete", response_class=RedirectResponse)
async def delete_book(book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Livre introuvable")
    db.delete(book)
    db.commit()
    return RedirectResponse(url="/books?flash=book_deleted", status_code=303)


# ─── Utilitaires ──────────────────────────────────────────────────────────────

def _parse_tags(raw: str) -> list[str]:
    """
    Convertit une chaîne de tags séparés par virgules en liste nettoyée.
    Ex. : "  aliénation , domination, " → ["aliénation", "domination"]
    """
    return [t.strip() for t in raw.split(",") if t.strip()]
