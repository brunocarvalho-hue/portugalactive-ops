# -*- coding: utf-8 -*-
"""
PortugalActive Ops — aplicação Flask.
Login + papéis de acesso (admin/operador), Settings (propriedades/clusters/fornecedores/tipos de limpeza),
Scheduler semanal com sugestão de fornecedor por custo/capacidade, SLA + Alertas com ações sugeridas.
"""
import io
import json
import os
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                    send_file, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = os.path.join(os.path.dirname(__file__), 'pa_ops.db')

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-troca-isto-em-producao')


def _from_json(value):
    if not value:
        return {}
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {}


app.jinja_env.filters['from_json'] = _from_json


# ------------------------------------------------------------------
# DB helpers
# ------------------------------------------------------------------
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys = ON')
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


# ------------------------------------------------------------------
# Auth
# ------------------------------------------------------------------
def current_user():
    uid = session.get('user_id')
    if not uid:
        return None
    return query('SELECT * FROM users WHERE id=? AND active=1', (uid,), one=True)


@app.before_request
def load_user():
    g.user = current_user()


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.user:
            return redirect(url_for('login', next=request.path))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.user:
            return redirect(url_for('login', next=request.path))
        if g.user['role'] != 'admin':
            abort(403)
        return view(*a, **kw)
    return wrapped


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user = query('SELECT * FROM users WHERE email=? AND active=1', (email,), one=True)
        if user and check_password_hash(user['password_hash'], password):
            session.clear()
            session['user_id'] = user['id']
            flash(f'Bem-vindo, {user["full_name"]}.', 'success')
            return redirect(request.args.get('next') or url_for('dashboard'))
        flash('Email ou password incorretos.', 'error')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# ------------------------------------------------------------------
# Dashboard
# ------------------------------------------------------------------
@app.route('/')
@login_required
def dashboard():
    open_alerts = query("SELECT COUNT(*) n FROM alerts WHERE estado='aberto'", one=True)['n']
    alta_alerts = query("SELECT COUNT(*) n FROM alerts WHERE estado='aberto' AND severidade='alta'", one=True)['n']
    today = datetime.now().date().isoformat()
    upcoming = query(
        """SELECT COUNT(*) n FROM checkouts WHERE checkout_date >= ?
           AND checkout_date <= ?""",
        (today, (datetime.now().date() + timedelta(days=6)).isoformat()), one=True)['n']
    sem_fornecedor = query(
        """SELECT COUNT(*) n FROM checkouts c
           LEFT JOIN cleaning_jobs j ON j.checkout_id=c.id
           WHERE j.id IS NULL AND c.checkout_date >= ?""", (today,), one=True)['n']
    n_properties = query('SELECT COUNT(*) n FROM properties WHERE active=1', one=True)['n']
    n_suppliers = query('SELECT COUNT(*) n FROM suppliers', one=True)['n']
    recent_alerts = query(
        "SELECT * FROM alerts WHERE estado='aberto' ORDER BY severidade='alta' DESC, created_at DESC LIMIT 6")
    return render_template('dashboard.html', open_alerts=open_alerts, alta_alerts=alta_alerts,
                            upcoming=upcoming, sem_fornecedor=sem_fornecedor, n_properties=n_properties,
                            n_suppliers=n_suppliers, recent_alerts=recent_alerts)


# ------------------------------------------------------------------
# Settings — Properties
# ------------------------------------------------------------------
@app.route('/settings/properties')
@admin_required
def settings_properties():
    q = request.args.get('q', '').strip()
    if q:
        rows = query(
            """SELECT p.*, c.concelho, c.macro_regiao FROM properties p LEFT JOIN clusters c ON c.id=p.cluster_id
               WHERE p.active=1 AND (p.titulo LIKE ? OR p.nick LIKE ? OR p.codigo_pa LIKE ?)
               ORDER BY c.concelho, p.titulo""",
            (f'%{q}%', f'%{q}%', f'%{q}%'))
    else:
        rows = query(
            """SELECT p.*, c.concelho, c.macro_regiao FROM properties p LEFT JOIN clusters c ON c.id=p.cluster_id
               WHERE p.active=1 ORDER BY c.concelho, p.titulo""")
    return render_template('settings_properties.html', properties=rows, q=q)


@app.route('/settings/properties/new', methods=['GET', 'POST'])
@admin_required
def settings_property_new():
    clusters = query('SELECT * FROM clusters ORDER BY macro_regiao, concelho')
    if request.method == 'POST':
        f = request.form
        pid = execute(
            """INSERT INTO properties (codigo_pa, nick, titulo, tipo, tipologia, tier, morada, cluster_id, distrito)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (f.get('codigo_pa') or None, f['nick'], f['titulo'], f.get('tipo'), f.get('tipologia'),
             f.get('tier'), f.get('morada'), f.get('cluster_id') or None, f.get('distrito')))
        flash('Propriedade criada.', 'success')
        return redirect(url_for('settings_property_edit', property_id=pid))
    return render_template('settings_property_edit.html', property=None, comments=[], clusters=clusters)


@app.route('/settings/properties/<int:property_id>', methods=['GET', 'POST'])
@admin_required
def settings_property_edit(property_id):
    clusters = query('SELECT * FROM clusters ORDER BY macro_regiao, concelho')
    prop = query('SELECT * FROM properties WHERE id=?', (property_id,), one=True)
    if not prop:
        abort(404)
    if request.method == 'POST':
        action = request.form.get('action', 'save')
        if action == 'save':
            f = request.form
            custom_attrs = {}
            keys = request.form.getlist('attr_key')
            vals = request.form.getlist('attr_val')
            for k, v in zip(keys, vals):
                if k.strip():
                    custom_attrs[k.strip()] = v.strip()
            execute(
                """UPDATE properties SET codigo_pa=?, nick=?, titulo=?, tipo=?, tipologia=?, tier=?, morada=?,
                   cluster_id=?, distrito=?, custom_attributes=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (f.get('codigo_pa') or None, f['nick'], f['titulo'], f.get('tipo'), f.get('tipologia'),
                 f.get('tier'), f.get('morada'), f.get('cluster_id') or None, f.get('distrito'),
                 json.dumps(custom_attrs, ensure_ascii=False), property_id))
            flash('Propriedade atualizada.', 'success')
        elif action == 'add_comment':
            label = request.form.get('label', '').strip()
            value = request.form.get('value', '').strip()
            is_sensitive = 1 if request.form.get('is_sensitive') else 0
            if label and value:
                execute(
                    """INSERT INTO property_comments (property_id, label, value, is_sensitive, created_by)
                       VALUES (?,?,?,?,?)""",
                    (property_id, label, value, is_sensitive, g.user['id']))
                flash('Nota adicionada.', 'success')
        elif action == 'delete_comment':
            execute('DELETE FROM property_comments WHERE id=? AND property_id=?',
                    (request.form.get('comment_id'), property_id))
            flash('Nota removida.', 'success')
        return redirect(url_for('settings_property_edit', property_id=property_id))

    comments = query('SELECT * FROM property_comments WHERE property_id=? ORDER BY created_at DESC', (property_id,))
    return render_template('settings_property_edit.html', property=prop, comments=comments, clusters=clusters)


# ------------------------------------------------------------------
# Settings — Clusters
# ------------------------------------------------------------------
@app.route('/settings/clusters', methods=['GET', 'POST'])
@admin_required
def settings_clusters():
    if request.method == 'POST':
        for cid, estado in zip(request.form.getlist('cluster_id'), request.form.getlist('estado')):
            execute('UPDATE clusters SET estado=? WHERE id=?', (estado, cid))
        flash('Clusters atualizados.', 'success')
        return redirect(url_for('settings_clusters'))
    only_presence = request.args.get('presenca') == '1'
    if only_presence:
        rows = query("SELECT * FROM clusters WHERE estado != 'Sem presença' ORDER BY macro_regiao, concelho")
    else:
        rows = query('SELECT * FROM clusters ORDER BY macro_regiao, concelho')
    return render_template('settings_clusters.html', clusters=rows, only_presence=only_presence)


# ------------------------------------------------------------------
# Settings — Suppliers
# ------------------------------------------------------------------
@app.route('/settings/suppliers')
@admin_required
def settings_suppliers():
    rows = query('SELECT * FROM suppliers ORDER BY tipo, nome')
    backups = {r['id']: r['nome'] for r in rows}
    return render_template('settings_suppliers.html', suppliers=rows, backups=backups)


@app.route('/settings/suppliers/<int:supplier_id>', methods=['GET', 'POST'])
@admin_required
def settings_supplier_edit(supplier_id):
    supplier = query('SELECT * FROM suppliers WHERE id=?', (supplier_id,), one=True)
    if not supplier:
        abort(404)
    all_suppliers = query('SELECT id, nome FROM suppliers WHERE id != ? ORDER BY nome', (supplier_id,))
    if request.method == 'POST':
        f = request.form
        execute(
            """UPDATE suppliers SET area_atuacao=?, estado=?, capacidade_dia=?, preco_hora=?, observacoes=?,
               fornecedor_reserva_id=? WHERE id=?""",
            (f.get('area_atuacao'), f.get('estado'), f.get('capacidade_dia') or None,
             f.get('preco_hora') or None, f.get('observacoes'), f.get('fornecedor_reserva_id') or None,
             supplier_id))
        flash('Fornecedor atualizado.', 'success')
        return redirect(url_for('settings_suppliers'))
    pricing = query(
        """SELECT sp.*, p.titulo as prop_titulo FROM supplier_pricing sp
           LEFT JOIN properties p ON p.id=sp.property_id WHERE sp.supplier_id=? ORDER BY sp.tipologia""",
        (supplier_id,))
    return render_template('settings_supplier_edit.html', supplier=supplier, pricing=pricing,
                            all_suppliers=all_suppliers)


# ------------------------------------------------------------------
# Settings — Cleaning types
# ------------------------------------------------------------------
@app.route('/settings/cleaning-types', methods=['GET', 'POST'])
@admin_required
def settings_cleaning_types():
    if request.method == 'POST':
        for ct_id, label, desc in zip(request.form.getlist('ct_id'), request.form.getlist('label'),
                                       request.form.getlist('descricao')):
            guest_req = 1 if request.form.get(f'guest_requested_{ct_id}') else 0
            guesty_sync = 1 if request.form.get(f'guesty_sync_{ct_id}') else 0
            execute('UPDATE cleaning_types SET label=?, descricao=?, guest_requested=?, guesty_sync=? WHERE id=?',
                    (label, desc, guest_req, guesty_sync, ct_id))
        flash('Tipos de limpeza atualizados.', 'success')
        return redirect(url_for('settings_cleaning_types'))
    rows = query('SELECT * FROM cleaning_types ORDER BY ordem')
    return render_template('settings_cleaning_types.html', types=rows)


# ------------------------------------------------------------------
# Settings — Users (access levels)
# ------------------------------------------------------------------
@app.route('/settings/users', methods=['GET', 'POST'])
@admin_required
def settings_users():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create':
            email = request.form['email'].strip().lower()
            existing = query('SELECT id FROM users WHERE email=?', (email,), one=True)
            if existing:
                flash('Já existe um utilizador com esse email.', 'error')
            else:
                execute('INSERT INTO users (email, password_hash, full_name, role) VALUES (?,?,?,?)',
                        (email, generate_password_hash(request.form['password']), request.form['full_name'],
                         request.form['role']))
                flash(f'Utilizador {email} criado.', 'success')
        elif action == 'toggle_active':
            uid = request.form.get('user_id')
            execute('UPDATE users SET active = 1 - active WHERE id=? AND id != ?', (uid, g.user['id']))
            flash('Estado do utilizador atualizado.', 'success')
        return redirect(url_for('settings_users'))
    rows = query('SELECT * FROM users ORDER BY role DESC, full_name')
    return render_template('settings_users.html', users=rows)


# ------------------------------------------------------------------
# Allocation engine (partilhado pelo scheduler e pelos alertas)
# ------------------------------------------------------------------
def get_property_by_query(q):
    if not q:
        return None
    row = query('SELECT * FROM properties WHERE codigo_pa=?', (q,), one=True)
    if row:
        return row
    row = query('SELECT * FROM properties WHERE nick=? COLLATE NOCASE', (q,), one=True)
    if row:
        return row
    row = query('SELECT * FROM properties WHERE nick LIKE ? OR titulo LIKE ?', (f'%{q}%', f'%{q}%'), one=True)
    return row


def options_for_property(prop, cleaning_type_id):
    """Devolve lista de (supplier_id, nome, custo, notas, capacidade) ordenada por custo, para uma propriedade."""
    concelho_row = query('SELECT concelho FROM clusters WHERE id=?', (prop['cluster_id'],), one=True)
    concelho = concelho_row['concelho'] if concelho_row else None

    opts = []
    # preços específicos da propriedade (overrides, ex. Daniela e Sónia, ou custo interno)
    rows = query(
        """SELECT sp.*, s.nome, s.tipo, s.capacidade_dia, s.estado as sup_estado FROM supplier_pricing sp
           JOIN suppliers s ON s.id=sp.supplier_id WHERE sp.property_id=?""",
        (prop['id'],))
    seen_suppliers = set()
    for r in rows:
        if r['sup_estado'] == 'Não activo':
            continue
        opts.append({'supplier_id': r['supplier_id'], 'nome': r['nome'], 'custo': r['preco'],
                     'notas': r['notas'] or '', 'capacidade': r['capacidade_dia'], 'tipo': r['tipo']})
        seen_suppliers.add(r['supplier_id'])

    # preços genéricos por tipologia (fornecedores cuja área de atuação inclui o concelho)
    if concelho and prop['tipologia']:
        rows = query(
            """SELECT sp.*, s.nome, s.tipo, s.area_atuacao, s.capacidade_dia, s.estado as sup_estado
               FROM supplier_pricing sp JOIN suppliers s ON s.id=sp.supplier_id
               WHERE sp.tipologia=? AND sp.property_id IS NULL""",
            (prop['tipologia'],))
        for r in rows:
            if r['supplier_id'] in seen_suppliers:
                continue
            if r['sup_estado'] == 'Não activo':
                continue
            area = [a.strip().lower() for a in (r['area_atuacao'] or '').split(',')]
            if r['tipo'] == 'interno' or concelho.lower() in area:
                opts.append({'supplier_id': r['supplier_id'], 'nome': r['nome'], 'custo': r['preco'],
                             'notas': '', 'capacidade': r['capacidade_dia'], 'tipo': r['tipo']})
    opts.sort(key=lambda o: o['custo'])
    return opts


def suggest_supplier(prop, cleaning_type_id, used_today):
    opts = options_for_property(prop, cleaning_type_id)
    if not opts:
        return None
    for o in opts:
        used = used_today.get(o['supplier_id'], 0)
        if o['capacidade'] is None or used < o['capacidade']:
            return o
    exceeded = dict(opts[0])
    exceeded['capacity_exceeded'] = True
    return exceeded


def allocate_week(start_date, end_date):
    checkouts = query(
        """SELECT c.*, p.titulo, p.tipologia, p.nick, p.morada, p.cluster_id
           FROM checkouts c JOIN properties p ON p.id=c.property_id
           WHERE c.checkout_date BETWEEN ? AND ? ORDER BY c.checkout_date""",
        (start_date, end_date))
    used_today = {}
    results = []
    last_date = None
    for co in checkouts:
        if co['checkout_date'] != last_date:
            used_today = {}
            last_date = co['checkout_date']
        job = query('SELECT * FROM cleaning_jobs WHERE checkout_id=?', (co['id'],), one=True)
        prop = query('SELECT * FROM properties WHERE id=?', (co['property_id'],), one=True)
        if job and job['overridden']:
            supplier = query('SELECT * FROM suppliers WHERE id=?', (job['supplier_id'],), one=True)
            sug = {'supplier_id': job['supplier_id'], 'nome': supplier['nome'] if supplier else '?',
                   'custo': job['cost'], 'notas': '', 'capacidade': None}
        else:
            sug = suggest_supplier(prop, co['cleaning_type_id'], used_today)
        if sug:
            used_today[sug['supplier_id']] = used_today.get(sug['supplier_id'], 0) + 1
        results.append({'checkout': co, 'job': job, 'suggestion': sug})
    return results


# ------------------------------------------------------------------
# Scheduler
# ------------------------------------------------------------------
@app.route('/scheduler', methods=['GET', 'POST'])
@login_required
def scheduler():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add_checkout':
            prop = get_property_by_query(request.form.get('property_query'))
            if not prop:
                flash('Propriedade não encontrada.', 'error')
            else:
                ct_id = request.form.get('cleaning_type_id') or None
                execute(
                    """INSERT INTO checkouts (property_id, checkout_date, next_checkin_date, cleaning_type_id,
                       notas) VALUES (?,?,?,?,?)""",
                    (prop['id'], request.form['checkout_date'], request.form.get('next_checkin_date') or None,
                     ct_id, request.form.get('notas', '')))
                flash('Checkout adicionado.', 'success')
        elif action == 'bulk_add':
            lines = [l.strip() for l in request.form.get('bulk_text', '').split('\n') if l.strip()]
            added, failed = 0, 0
            for line in lines:
                parts = [p.strip() for p in line.split(',')]
                if len(parts) < 2:
                    failed += 1
                    continue
                prop = get_property_by_query(parts[0])
                if not prop:
                    failed += 1
                    continue
                notas = ','.join(parts[2:]).strip() if len(parts) > 2 else ''
                execute('INSERT INTO checkouts (property_id, checkout_date, notas) VALUES (?,?,?)',
                        (prop['id'], parts[1], notas))
                added += 1
            flash(f'{added} checkouts adicionados, {failed} não reconhecidos.', 'success' if added else 'error')
        elif action == 'delete_checkout':
            execute('DELETE FROM checkouts WHERE id=?', (request.form.get('checkout_id'),))
            flash('Checkout removido.', 'success')
        elif action == 'override':
            checkout_id = request.form.get('checkout_id')
            supplier_id = request.form.get('supplier_id')
            existing = query('SELECT * FROM cleaning_jobs WHERE checkout_id=?', (checkout_id,), one=True)
            if supplier_id:
                pricing = query(
                    """SELECT preco FROM supplier_pricing WHERE supplier_id=? AND
                       (property_id=(SELECT property_id FROM checkouts WHERE id=?) OR property_id IS NULL)
                       ORDER BY property_id DESC LIMIT 1""",
                    (supplier_id, checkout_id), one=True)
                cost = pricing['preco'] if pricing else 0
                if existing:
                    execute('UPDATE cleaning_jobs SET supplier_id=?, cost=?, overridden=1 WHERE id=?',
                            (supplier_id, cost, existing['id']))
                else:
                    execute(
                        'INSERT INTO cleaning_jobs (checkout_id, supplier_id, cost, overridden) VALUES (?,?,?,1)',
                        (checkout_id, supplier_id, cost))
            elif existing:
                execute('DELETE FROM cleaning_jobs WHERE id=?', (existing['id'],))
        elif action == 'confirm_suggestions':
            start = request.form.get('start_date')
            end = request.form.get('end_date')
            for r in allocate_week(start, end):
                if r['job'] or not r['suggestion']:
                    continue
                execute(
                    """INSERT INTO cleaning_jobs (checkout_id, supplier_id, cost, status)
                       VALUES (?,?,?,'confirmado')""",
                    (r['checkout']['id'], r['suggestion']['supplier_id'], r['suggestion']['custo']))
            flash('Sugestões confirmadas para a semana.', 'success')
        elif action == 'mark_status':
            job_id = request.form.get('job_id')
            status = request.form.get('status')
            field = 'confirmed_at' if status == 'confirmado' else ('done_at' if status == 'feito' else None)
            if field:
                execute(f'UPDATE cleaning_jobs SET status=?, {field}=CURRENT_TIMESTAMP WHERE id=?', (status, job_id))
            else:
                execute('UPDATE cleaning_jobs SET status=? WHERE id=?', (status, job_id))
            flash('Estado atualizado.', 'success')
        return redirect(url_for('scheduler', start=request.args.get('start', '')))

    start_str = request.args.get('start')
    start_date = datetime.strptime(start_str, '%Y-%m-%d').date() if start_str else datetime.now().date()
    end_date = start_date + timedelta(days=13)  # 2 semanas de vista, alinhado com o aviso de 6 dias

    results = allocate_week(start_date.isoformat(), end_date.isoformat())
    today = datetime.now().date()
    for r in results:
        co_date = datetime.strptime(r['checkout']['checkout_date'], '%Y-%m-%d').date()
        r['days_until'] = (co_date - today).days
        r['critical'] = r['days_until'] < 6
        r['same_day_turn'] = bool(r['checkout']['next_checkin_date'] == r['checkout']['checkout_date'])

    by_date = {}
    for r in results:
        by_date.setdefault(r['checkout']['checkout_date'], []).append(r)

    properties = query('SELECT * FROM properties WHERE active=1 ORDER BY titulo')
    cleaning_types = query('SELECT * FROM cleaning_types ORDER BY ordem')
    suppliers = query('SELECT * FROM suppliers ORDER BY nome')
    total_cost = sum((r['suggestion']['custo'] if r['suggestion'] else 0) for r in results)
    n_critical = sum(1 for r in results if r['critical'])
    n_sem = sum(1 for r in results if not r['suggestion'])

    return render_template('scheduler.html', by_date=sorted(by_date.items()), properties=properties,
                            cleaning_types=cleaning_types, suppliers=suppliers, start_date=start_date,
                            end_date=end_date, total_cost=total_cost, n_checkouts=len(results),
                            n_critical=n_critical, n_sem=n_sem,
                            prev_start=(start_date - timedelta(days=14)).isoformat(),
                            next_start=(start_date + timedelta(days=14)).isoformat())


@app.route('/scheduler/pdf/<int:supplier_id>')
@login_required
def scheduler_pdf(supplier_id):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    start_str = request.args.get('start')
    start_date = datetime.strptime(start_str, '%Y-%m-%d').date() if start_str else datetime.now().date()
    end_date = start_date + timedelta(days=13)
    supplier = query('SELECT * FROM suppliers WHERE id=?', (supplier_id,), one=True)
    if not supplier:
        abort(404)

    results = allocate_week(start_date.isoformat(), end_date.isoformat())
    rows = [r for r in results if r['suggestion'] and r['suggestion']['supplier_id'] == supplier_id]
    rows.sort(key=lambda r: r['checkout']['checkout_date'])

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=18 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    title_style = styles['Heading1']
    title_style.textColor = colors.HexColor('#1F4E3D')
    elements = [Paragraph('PortugalActive — Calendário de Limpezas', title_style),
                Paragraph(f'Fornecedor: {supplier["nome"]}', styles['Normal']),
                Paragraph(f'Semana de {start_date.strftime("%d/%m/%Y")} a {end_date.strftime("%d/%m/%Y")}',
                          styles['Normal']),
                Spacer(1, 10)]

    data = [['Dia', 'Propriedade', 'Morada', 'Tip.', 'Custo', 'Notas']]
    total = 0
    for r in rows:
        d = datetime.strptime(r['checkout']['checkout_date'], '%Y-%m-%d')
        custo = r['suggestion']['custo'] or 0
        total += custo
        notas = (r['checkout']['notas'] or '') + (' | ' + r['suggestion']['notas'] if r['suggestion']['notas'] else '')
        data.append([d.strftime('%a %d/%m'), r['checkout']['titulo'][:40], (r['checkout']['morada'] or '')[:35],
                     r['checkout']['tipologia'] or '', f'€{custo:.2f}', notas[:50]])

    table = Table(data, repeatRows=1, colWidths=[22 * mm, 45 * mm, 45 * mm, 12 * mm, 18 * mm, 45 * mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1F4E3D')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, -1), 7.5),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#EAF2EE')]),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    elements.append(table)
    elements.append(Spacer(1, 10))
    elements.append(Paragraph(f'Total estimado: €{total:.2f}', styles['Normal']))
    doc.build(elements)
    buf.seek(0)
    fname = f"Calendario_{supplier['nome'].replace(' ', '_')}.pdf"
    return send_file(buf, as_attachment=True, download_name=fname, mimetype='application/pdf')


# ------------------------------------------------------------------
# SLA & Alerts
# ------------------------------------------------------------------
@app.route('/sla')
@login_required
def sla_dashboard():
    suppliers = query('SELECT * FROM suppliers ORDER BY nome')
    stats = []
    for s in suppliers:
        total = query('SELECT COUNT(*) n FROM sla_records WHERE supplier_id=?', (s['id'],), one=True)['n']
        compliant = query('SELECT COUNT(*) n FROM sla_records WHERE supplier_id=? AND compliant=1',
                           (s['id'],), one=True)['n']
        avg_rating = query(
            """SELECT AVG(r.cleanliness_rating) a FROM reviews r
               JOIN checkouts c ON c.id=r.checkout_id
               JOIN cleaning_jobs j ON j.checkout_id=c.id WHERE j.supplier_id=?""",
            (s['id'],), one=True)['a']
        stats.append({
            'supplier': s, 'total': total, 'compliant': compliant,
            'pct': round(100 * compliant / total, 1) if total else None,
            'avg_rating': round(avg_rating, 2) if avg_rating else None,
        })
    rules = query('SELECT * FROM sla_rules WHERE active=1')
    return render_template('sla_dashboard.html', stats=stats, rules=rules)


@app.route('/sla/rules', methods=['GET', 'POST'])
@admin_required
def sla_rules_page():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create':
            execute(
                """INSERT INTO sla_rules (supplier_id, metric, descricao, limite, penalizacao)
                   VALUES (?,?,?,?,?)""",
                (request.form.get('supplier_id') or None, request.form['metric'], request.form['descricao'],
                 request.form['limite'], request.form.get('penalizacao', '')))
            flash('Regra de SLA criada.', 'success')
        elif action == 'toggle':
            execute('UPDATE sla_rules SET active = 1 - active WHERE id=?', (request.form.get('rule_id'),))
        return redirect(url_for('sla_rules_page'))
    rules = query(
        """SELECT r.*, s.nome as supplier_nome FROM sla_rules r LEFT JOIN suppliers s ON s.id=r.supplier_id
           ORDER BY r.active DESC, r.metric""")
    suppliers = query('SELECT id, nome FROM suppliers ORDER BY nome')
    return render_template('sla_rules.html', rules=rules, suppliers=suppliers)


@app.route('/sla/reviews', methods=['GET', 'POST'])
@login_required
def sla_reviews():
    if request.method == 'POST':
        checkout_id = request.form.get('checkout_id')
        execute(
            """INSERT INTO reviews (checkout_id, origem, rating, cleanliness_rating, comentario)
               VALUES (?,?,?,?,?)""",
            (checkout_id, request.form.get('origem', 'Manual'), request.form.get('rating') or None,
             request.form.get('cleanliness_rating') or None, request.form.get('comentario', '')))
        # regista automaticamente cumprimento/incumprimento de qualidade
        job = query('SELECT * FROM cleaning_jobs WHERE checkout_id=?', (checkout_id,), one=True)
        cr = request.form.get('cleanliness_rating')
        if job and cr:
            compliant = 1 if float(cr) >= 4.0 else 0
            execute(
                """INSERT INTO sla_records (cleaning_job_id, supplier_id, metric, compliant, detalhe)
                   VALUES (?,?,?,?,?)""",
                (job['id'], job['supplier_id'], 'qualidade', compliant, f'Review importada: nota {cr}'))
        flash('Review importada.', 'success')
        return redirect(url_for('sla_reviews'))
    recent_checkouts = query(
        """SELECT c.id, c.checkout_date, p.titulo FROM checkouts c JOIN properties p ON p.id=c.property_id
           ORDER BY c.checkout_date DESC LIMIT 100""")
    reviews = query(
        """SELECT r.*, p.titulo FROM reviews r JOIN checkouts c ON c.id=r.checkout_id
           JOIN properties p ON p.id=c.property_id ORDER BY r.imported_at DESC LIMIT 30""")
    return render_template('sla_reviews.html', checkouts=recent_checkouts, reviews=reviews)


ALERT_ACTIONS = {
    'critico_sem_confirmacao': 'Confirmar já com o fornecedor ou reatribuir ao fornecedor reserva',
    'sem_fornecedor': 'Atribuir fornecedor manualmente em Scheduler — nenhum cobre esta propriedade/concelho',
    'sla_pontualidade': 'Contactar o fornecedor; considerar reatribuir ao fornecedor reserva se reincidente',
    'sla_qualidade': 'Rever com o fornecedor; considerar auditoria à próxima limpeza',
    'mesmo_dia_turnaround': 'Confirmar horário exato com o fornecedor — checkout e check-in no mesmo dia',
}


def generate_alerts():
    """Analisa checkouts/jobs/sla_records e cria alertas com ação sugerida. Evita duplicados em aberto."""
    created = 0
    today = datetime.now().date()

    def alert_exists(tipo, checkout_id=None, cleaning_job_id=None, supplier_id=None):
        row = query(
            """SELECT id FROM alerts WHERE tipo=? AND estado='aberto'
               AND (checkout_id IS ?) AND (cleaning_job_id IS ? ) AND (supplier_id IS ?)""",
            (tipo, checkout_id, cleaning_job_id, supplier_id), one=True)
        return row is not None

    # 1) checkouts críticos (<6 dias) sem job confirmado
    checkouts = query(
        """SELECT c.*, p.titulo FROM checkouts c JOIN properties p ON p.id=c.property_id
           WHERE c.checkout_date >= ? AND c.checkout_date <= ?""",
        (today.isoformat(), (today + timedelta(days=6)).isoformat()))
    for co in checkouts:
        job = query('SELECT * FROM cleaning_jobs WHERE checkout_id=?', (co['id'],), one=True)
        prop = query('SELECT * FROM properties WHERE id=?', (co['property_id'],), one=True)
        if not job:
            opts = options_for_property(prop, co['cleaning_type_id'])
            if not opts:
                if not alert_exists('sem_fornecedor', co['id']):
                    execute(
                        """INSERT INTO alerts (tipo, severidade, checkout_id, mensagem, acao_sugerida)
                           VALUES ('sem_fornecedor','alta',?,?,?)""",
                        (co['id'],
                         f"{co['titulo']} — checkout {co['checkout_date']} sem nenhum fornecedor com cobertura.",
                         ALERT_ACTIONS['sem_fornecedor']))
                    created += 1
            else:
                # há fornecedores possíveis mas ninguém foi ainda confirmado/atribuído — checkout está crítico
                if not alert_exists('critico_sem_confirmacao', co['id']):
                    execute(
                        """INSERT INTO alerts (tipo, severidade, supplier_id, checkout_id, mensagem, acao_sugerida)
                           VALUES ('critico_sem_confirmacao','alta',?,?,?,?)""",
                        (opts[0]['supplier_id'], co['id'],
                         f"{co['titulo']} — checkout a {(datetime.strptime(co['checkout_date'],'%Y-%m-%d').date()-today).days} dia(s), ainda sem fornecedor atribuído (sugestão: {opts[0]['nome']}).",
                         ALERT_ACTIONS['critico_sem_confirmacao']))
                    created += 1
            continue
        if job['status'] == 'sugerido':
            if not alert_exists('critico_sem_confirmacao', co['id']):
                execute(
                    """INSERT INTO alerts (tipo, severidade, supplier_id, checkout_id, cleaning_job_id, mensagem, acao_sugerida)
                       VALUES ('critico_sem_confirmacao','alta',?,?,?,?,?)""",
                    (job['supplier_id'], co['id'], job['id'],
                     f"{co['titulo']} — checkout a {(datetime.strptime(co['checkout_date'],'%Y-%m-%d').date()-today).days} dia(s), ainda sem confirmação do fornecedor.",
                     ALERT_ACTIONS['critico_sem_confirmacao']))
                created += 1
        if co['next_checkin_date'] == co['checkout_date']:
            if not alert_exists('mesmo_dia_turnaround', co['id']):
                execute(
                    """INSERT INTO alerts (tipo, severidade, supplier_id, checkout_id, cleaning_job_id, mensagem, acao_sugerida)
                       VALUES ('mesmo_dia_turnaround','media',?,?,?,?,?)""",
                    (job['supplier_id'], co['id'], job['id'],
                     f"{co['titulo']} — check-in do próximo hóspede no MESMO DIA do checkout ({co['checkout_date']}).",
                     ALERT_ACTIONS['mesmo_dia_turnaround']))
                created += 1

    # 2) incumprimentos de SLA recentes (pontualidade/qualidade) por fornecedor
    suppliers = query('SELECT * FROM suppliers')
    for s in suppliers:
        recent_fail = query(
            """SELECT metric, COUNT(*) n FROM sla_records WHERE supplier_id=? AND compliant=0
               AND recorded_at >= datetime('now','-30 days') GROUP BY metric HAVING COUNT(*) >= 2""",
            (s['id'],))
        for rf in recent_fail:
            tipo = 'sla_pontualidade' if rf['metric'] == 'pontualidade' else 'sla_qualidade'
            if not alert_exists(tipo, None, None, s['id']):
                execute(
                    """INSERT INTO alerts (tipo, severidade, supplier_id, mensagem, acao_sugerida)
                       VALUES (?,?,?,?,?)""",
                    (tipo, 'alta', s['id'],
                     f"{s['nome']} — {rf['n']} incumprimento(s) de {rf['metric']} nos últimos 30 dias.",
                     ALERT_ACTIONS[tipo]))
                created += 1
    return created


@app.route('/alerts', methods=['GET', 'POST'])
@login_required
def alerts_page():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'scan':
            n = generate_alerts()
            flash(f'{n} novo(s) alerta(s) gerado(s).', 'success')
        elif action == 'resolve':
            execute("UPDATE alerts SET estado='resolvido', resolved_at=CURRENT_TIMESTAMP WHERE id=?",
                    (request.form.get('alert_id'),))
            flash('Alerta marcado como resolvido.', 'success')
        elif action == 'em_curso':
            execute("UPDATE alerts SET estado='em_curso' WHERE id=?", (request.form.get('alert_id'),))
        elif action == 'reassign_backup':
            alert = query('SELECT * FROM alerts WHERE id=?', (request.form.get('alert_id'),), one=True)
            if alert['cleaning_job_id']:
                # já existe um job (sugestão automática ou override) — troca o fornecedor desse job
                job = query('SELECT * FROM cleaning_jobs WHERE id=?', (alert['cleaning_job_id'],), one=True)
                supplier = query('SELECT * FROM suppliers WHERE id=?', (job['supplier_id'],), one=True)
                if supplier and supplier['fornecedor_reserva_id']:
                    execute('UPDATE cleaning_jobs SET supplier_id=?, overridden=1 WHERE id=?',
                            (supplier['fornecedor_reserva_id'], job['id']))
                    execute("UPDATE alerts SET estado='resolvido', resolved_at=CURRENT_TIMESTAMP WHERE id=?",
                            (alert['id'],))
                    flash('Reatribuído ao fornecedor reserva.', 'success')
                else:
                    flash('Este fornecedor não tem fornecedor reserva definido (Settings → Fornecedores).', 'error')
            elif alert['checkout_id']:
                # ainda sem job criado — cria já um job confirmado com o fornecedor reserva do sugerido
                supplier = query('SELECT * FROM suppliers WHERE id=?', (alert['supplier_id'],), one=True)
                if supplier and supplier['fornecedor_reserva_id']:
                    backup = query('SELECT * FROM suppliers WHERE id=?', (supplier['fornecedor_reserva_id'],), one=True)
                    checkout = query('SELECT * FROM checkouts WHERE id=?', (alert['checkout_id'],), one=True)
                    pricing = query(
                        """SELECT preco FROM supplier_pricing WHERE supplier_id=? AND
                           (property_id=? OR property_id IS NULL) ORDER BY property_id DESC LIMIT 1""",
                        (backup['id'], checkout['property_id']), one=True)
                    cost = pricing['preco'] if pricing else 0
                    execute(
                        """INSERT INTO cleaning_jobs (checkout_id, supplier_id, cost, overridden, status)
                           VALUES (?,?,?,1,'confirmado')""",
                        (checkout['id'], backup['id'], cost))
                    execute("UPDATE alerts SET estado='resolvido', resolved_at=CURRENT_TIMESTAMP WHERE id=?",
                            (alert['id'],))
                    flash(f"Atribuído ao fornecedor reserva ({backup['nome']}).", 'success')
                else:
                    flash('Este fornecedor não tem fornecedor reserva definido (Settings → Fornecedores).', 'error')
            else:
                flash('Não foi possível reatribuir — sem checkout associado a este alerta.', 'error')
        return redirect(url_for('alerts_page'))

    estado_filter = request.args.get('estado', 'aberto')
    rows = query(
        """SELECT a.*, s.nome as supplier_nome FROM alerts a LEFT JOIN suppliers s ON s.id=a.supplier_id
           WHERE a.estado=? ORDER BY a.severidade='alta' DESC, a.severidade='media' DESC, a.created_at DESC""",
        (estado_filter,))
    return render_template('alerts.html', alerts=rows, estado_filter=estado_filter)


if __name__ == '__main__':
    if not os.path.exists(DB_PATH):
        print('Base de dados não encontrada — corre primeiro: python3 seed_data.py')
    app.run(debug=True, host='127.0.0.1', port=5055)
