# routers/books.py — Mode 1 : livres, fiches de lecture et statistiques.
#
# Routes :
#   GET  /books                 liste (q, type, status, year_read, sort)
#   GET  /books/new             formulaire de création
#   POST /books                 création
#   GET  /books/stats           statistiques de lecture + classement (param: year)
#   GET  /books/{id}            fiche détaillée
#   POST /books/{id}/notes      notes brutes
#   POST /books/{id}/generate   fiche IA
#   GET  /books/{id}/edit       formulaire d'édition
#   POST /books/{id}/edit       mise à jour
#   POST /books/{id}/delete     suppression
#
# Statuts : pas_ouvert | en_cours | terminé
# L'année de lecture d'un livre = année de date_finished (YYYY-MM-DD).

import json
import traceback
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Book
from app.services.ai_books import generate_book_summary

router = APIRouter(prefix='/books', tags=['books'])

BOOK_TYPES = [
    ('roman',           'Roman'),
    ('essai_philo',     'Essai philosophique'),
    ('essai_politique', 'Essai politique'),
    ('socio',           'Sociologie'),
]
BOOK_STATUSES = [
    ('pas_ouvert', 'Pas ouvert'),
    ('en_cours',   'En cours'),
    ('terminé',    'Terminé'),
]
VALID_STATUSES = [s[0] for s in BOOK_STATUSES]
SORT_OPTIONS = [
    ('created_at_desc',    "Date d'ajout (récent)"),
    ('created_at_asc',     "Date d'ajout (ancien)"),
    ('title_asc',          'Titre A→Z'),
    ('title_desc',         'Titre Z→A'),
    ('author_asc',         'Auteur A→Z'),
    ('year_desc',          'Année de parution (récent)'),
    ('year_asc',           'Année de parution (ancien)'),
    ('date_finished_desc', 'Date de fin de lecture (récent)'),
    ('rating_desc',        'Note (meilleure)'),
]


def _year_of(book: Book) -> Optional[int]:
    d = book.date_finished or ''
    return int(d[:4]) if d[:4].isdigit() else None


def _clean_status(status: str) -> str:
    return status if status in VALID_STATUSES else 'en_cours'


# ─── Liste des livres ─────────────────────────────────────────────────────────

@router.get('', response_class=HTMLResponse)
async def list_books(
    request: Request,
    db: Session = Depends(get_db),
    q:         Optional[str] = Query(None),
    type:      Optional[str] = Query(None),
    status:    Optional[str] = Query(None),
    year_read: Optional[str] = Query(None, description="Année de fin de lecture, ou 'none' pour les terminés sans date"),
    sort:      Optional[str] = Query('created_at_desc'),
):
    query = db.query(Book)

    if q:
        term = f'%{q.lower()}%'
        query = query.filter(or_(
            Book.title.ilike(term),
            Book.author.ilike(term),
            Book.publisher.ilike(term),
            Book.tags.ilike(term),
            Book.user_notes.ilike(term),
        ))

    if type and type in [t[0] for t in BOOK_TYPES]:
        query = query.filter(Book.type == type)
    if status and status in VALID_STATUSES:
        query = query.filter(Book.status == status)

    if year_read == 'none':
        query = query.filter(
            Book.status == 'terminé',
            or_(Book.date_finished.is_(None), Book.date_finished == ''),
        )
    elif year_read and year_read.isdigit():
        query = query.filter(Book.date_finished.like(f'{year_read}%'))

    sort_map = {
        'created_at_desc':    Book.created_at.desc(),
        'created_at_asc':     Book.created_at.asc(),
        'title_asc':          Book.title.asc(),
        'title_desc':         Book.title.desc(),
        'author_asc':         Book.author.asc(),
        'year_desc':          Book.year.desc().nulls_last(),
        'year_asc':           Book.year.asc().nulls_last(),
        'date_finished_desc': Book.date_finished.desc().nulls_last(),
        'rating_desc':        Book.rating.desc().nulls_last(),
    }
    books = query.order_by(sort_map.get(sort, Book.created_at.desc())).all()

    all_dates = db.query(Book.date_finished).filter(Book.date_finished.isnot(None)).all()
    year_options = sorted({d[0][:4] for d in all_dates if d[0] and d[0][:4].isdigit()}, reverse=True)

    return request.app.state.templates.TemplateResponse(
        'books/list.html',
        {
            'request':       request,
            'books':         books,
            'q':             q or '',
            'filter_type':   type or '',
            'filter_status': status or '',
            'filter_year':   year_read or '',
            'year_options':  year_options,
            'sort':          sort or 'created_at_desc',
            'book_types':    BOOK_TYPES,
            'book_statuses': BOOK_STATUSES,
            'sort_options':  SORT_OPTIONS,
        },
    )


# ─── Formulaire de création ───────────────────────────────────────────────────

@router.get('/new', response_class=HTMLResponse)
async def new_book_form(request: Request):
    return request.app.state.templates.TemplateResponse(
        'books/new.html',
        {'request': request, 'book_types': BOOK_TYPES, 'book_statuses': BOOK_STATUSES},
    )


# ─── Statistiques (déclarée AVANT /{book_id}) ─────────────────────────────────

@router.get('/stats', response_class=HTMLResponse)
async def books_stats(
    request: Request,
    year: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    books = db.query(Book).all()
    finished = [b for b in books if b.status == 'terminé']

    by_year: dict[int, list[Book]] = {}
    undated = []
    for b in finished:
        y = _year_of(b)
        if y is None:
            undated.append(b)
        else:
            by_year.setdefault(y, []).append(b)

    years_rows = []
    for y in sorted(by_year, reverse=True):
        bs = by_year[y]
        rated = [b.rating for b in bs if b.rating]
        years_rows.append({
            'year':  y,
            'count': len(bs),
            'rated': len(rated),
            'avg':   round(sum(rated) / len(rated), 2) if rated else None,
        })
    max_count = max([r['count'] for r in years_rows], default=1)

    selected = int(year) if year and year.isdigit() else None
    pool = by_year.get(selected, []) if selected else finished

    rated_pool = sorted(
        [b for b in pool if b.rating],
        key=lambda b: (-b.rating, (b.title or '').lower()),
    )
    ranking, prev, rank = [], None, 0
    for i, b in enumerate(rated_pool, 1):
        if b.rating != prev:
            rank, prev = i, b.rating
        ranking.append((rank, b))

    avg_rating = round(sum(b.rating for b in rated_pool) / len(rated_pool), 2) if rated_pool else None
    type_counts = Counter(b.type_label for b in pool).most_common()
    dist = [(n, sum(1 for b in rated_pool if b.rating == n)) for n in range(5, 0, -1)]
    status_counts = Counter(b.status for b in books)

    return request.app.state.templates.TemplateResponse(
        'books/stats.html',
        {
            'request':       request,
            'selected':      selected,
            'years_rows':    years_rows,
            'max_count':     max_count,
            'pool_count':    len(pool),
            'rated_count':   len(rated_pool),
            'avg_rating':    avg_rating,
            'ranking':       ranking[:20],
            'ranking_total': len(ranking),
            'type_counts':   type_counts,
            'dist':          dist,
            'undated_count': len(undated),
            'status_counts': status_counts,
            'nb_total':      len(books),
        },
    )


# ─── Enregistrement d'un nouveau livre ───────────────────────────────────────

@router.post('', response_class=RedirectResponse)
async def create_book(
    request: Request,
    title:    str          = Form(...),
    author:   str          = Form(...),
    type:     str          = Form(...),
    status:   str          = Form(...),
    publisher:str          = Form(''),
    year:     Optional[str]= Form(None),
    rating:   Optional[str]= Form(None),
    tags_raw: str          = Form(''),
    date_started:  str     = Form(''),
    date_finished: str     = Form(''),
    cover_url:     str     = Form(''),
    db: Session = Depends(get_db),
):
    book = Book(
        title         = title.strip(),
        author        = author.strip(),
        type          = type,
        status        = _clean_status(status),
        publisher     = publisher.strip() or None,
        year          = int(year) if year and year.strip().isdigit() else None,
        rating        = int(rating) if rating and rating.strip().isdigit() else None,
        tags          = json.dumps(_parse_tags(tags_raw), ensure_ascii=False),
        date_started  = date_started.strip() or None,
        date_finished = date_finished.strip() or None,
        cover_url     = cover_url.strip() or None,
    )
    db.add(book)
    db.commit()
    db.refresh(book)
    return RedirectResponse(url=f'/books/{book.id}', status_code=303)


# ─── Fiche détaillée ──────────────────────────────────────────────────────────

@router.get('/{book_id}', response_class=HTMLResponse)
async def book_detail(request: Request, book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')
    return request.app.state.templates.TemplateResponse(
        'books/detail.html',
        {'request': request, 'book': book},
    )


# ─── Notes brutes ─────────────────────────────────────────────────────────────

@router.post('/{book_id}/notes', response_class=RedirectResponse)
async def update_notes(
    book_id: int,
    notes:   str = Form(''),
    db: Session  = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')
    book.user_notes = notes.strip() or None
    db.commit()
    return RedirectResponse(url=f'/books/{book_id}?flash=notes_saved', status_code=303)


# ─── Génération de la fiche IA ────────────────────────────────────────────────

@router.post('/{book_id}/generate', response_class=RedirectResponse)
async def generate_fiche(
    request: Request,
    book_id: int,
    db: Session = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')

    try:
        result = generate_book_summary(book)
    except Exception as e:
        error_detail = traceback.format_exc()
        return request.app.state.templates.TemplateResponse(
            'books/detail.html',
            {
                'request':      request,
                'book':         book,
                'error':        f'Erreur lors de la génération IA : {e}',
                'error_detail': error_detail,
            },
            status_code=500,
        )

    def _to_str(val) -> str:
        if isinstance(val, list):
            return '\n'.join(str(v) for v in val)
        return str(val) if val is not None else ''

    book.ai_summary         = _to_str(result.get('summary'))
    book.ai_concepts        = _to_str(result.get('concepts'))
    book.ai_quotes          = _to_str(result.get('quotes'))
    book.ai_links_to_themes = _to_str(result.get('links_to_themes'))
    book.ai_usage_ideas     = _to_str(result.get('usage_ideas'))
    db.commit()

    return RedirectResponse(url=f'/books/{book_id}?flash=fiche_generated', status_code=303)


# ─── Édition ──────────────────────────────────────────────────────────────────

@router.get('/{book_id}/edit', response_class=HTMLResponse)
async def edit_book_form(request: Request, book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')
    return request.app.state.templates.TemplateResponse(
        'books/edit.html',
        {'request': request, 'book': book, 'book_types': BOOK_TYPES, 'book_statuses': BOOK_STATUSES},
    )


@router.post('/{book_id}/edit', response_class=RedirectResponse)
async def update_book(
    book_id:  int,
    title:    str          = Form(...),
    author:   str          = Form(...),
    type:     str          = Form(...),
    status:   str          = Form(...),
    publisher:str          = Form(''),
    year:     Optional[str]= Form(None),
    rating:   Optional[str]= Form(None),
    tags_raw: str          = Form(''),
    date_started:  str     = Form(''),
    date_finished: str     = Form(''),
    cover_url:     str     = Form(''),
    db: Session = Depends(get_db),
):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')

    book.title         = title.strip()
    book.author        = author.strip()
    book.type          = type
    book.status        = _clean_status(status)
    book.publisher     = publisher.strip() or None
    book.year          = int(year)   if year   and year.strip().isdigit()   else None
    book.rating        = int(rating) if rating and rating.strip().isdigit() else None
    book.tags          = json.dumps(_parse_tags(tags_raw), ensure_ascii=False)
    book.date_started  = date_started.strip()  or None
    book.date_finished = date_finished.strip() or None
    book.cover_url     = cover_url.strip()     or None

    db.commit()
    return RedirectResponse(url=f'/books/{book_id}?flash=book_updated', status_code=303)


# ─── Suppression ──────────────────────────────────────────────────────────────

@router.post('/{book_id}/delete', response_class=RedirectResponse)
async def delete_book(book_id: int, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail='Livre introuvable')
    db.delete(book)
    db.commit()
    return RedirectResponse(url='/books?flash=book_deleted', status_code=303)


# ─── Utilitaires ──────────────────────────────────────────────────────────────

def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(',') if t.strip()]
