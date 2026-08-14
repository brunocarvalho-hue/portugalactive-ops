# -*- coding: utf-8 -*-
"""
Popula a base de dados a partir dos dados já compilados nesta conversa:
- concelhos_nuts2.py: os 308 concelhos de Portugal com Tier 1 (macro-região)
- scheduler_data.json: propriedades, custos internos, fornecedores externos, proposta Daniela e Sónia
Corre uma vez (ou sempre que quiseres repor os dados de base): `python3 seed_data.py`
"""
import json
import sqlite3
from werkzeug.security import generate_password_hash

from concelhos_nuts2 import CONCELHO_NUTS2

DB_PATH = 'pa_ops.db'

# Estado atual (dos concelhos com propriedades reais) — igual ao que já tínhamos no Excel.
CONCELHO_ESTADO = {
    "Viana do Castelo": "Núcleo", "Caminha": "Satélite", "Arcos de Valdevez": "Satélite",
    "Ponte de Lima": "Satélite", "Esposende": "Satélite", "Porto": "Regional",
    "Vila Nova de Gaia": "Outlier", "Trofa": "Outlier", "Amarante": "Outlier",
    "Guimarães": "Outlier", "Vila Verde": "Outlier", "Vila Nova de Famalicão": "Outlier",
    "Fafe": "Outlier", "Nazaré": "Outlier", "Ferreira do Alentejo": "Outlier",
    "Barreiro": "Outlier",  # Aloja&Brilho — nova propriedade
}

CLEANING_TYPES = [
    ('checkin_out', 'Checkin/Checkout', 'Propriedade pronta para um novo checkin — limpeza completa padrão.', 0, 1, 1),
    ('refresh', 'Refresh', 'Propriedade já limpa, mas é preciso arejar a casa e garantir que não há maus cheiros ou pó.', 0, 0, 2),
    ('daily', 'Limpeza diária', 'Ativada apenas a pedido do hóspede — deve sincronizar com o Guesty.', 1, 1, 3),
    ('deep', 'Deep cleaning', 'Ativada a pedido do hóspede — limpeza mais profunda que o checkin/checkout normal.', 1, 0, 4),
]

SLA_RULES = [
    (None, 'pontualidade', 'A limpeza deve começar dentro da janela combinada com o fornecedor', 'início ≤ 30 min após checkout', 'Aviso; 3as reincidências no mês → revisão de contrato'),
    (None, 'turnaround', 'A propriedade tem de estar pronta antes do check-in seguinte', 'concluído ≥ 60 min antes do próximo check-in', 'Aviso + registo; recorrência → penalização a combinar'),
    (None, 'qualidade', 'Nota mínima de limpeza nas reviews associadas à estadia', 'nota de limpeza ≥ 4.0 / 5', 'Revisão do fornecedor após 2 reviews abaixo do limite'),
]


def load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def main():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(open('schema.sql', encoding='utf-8').read())
    cur = conn.cursor()

    # ---- utilizador admin de arranque ----
    cur.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO users (email, password_hash, full_name, role) VALUES (?,?,?,?)",
            ('bruno@portugalactive.pt', generate_password_hash('portugalactive2026'), 'Bruno', 'admin')
        )
        print('Utilizador admin criado: bruno@portugalactive.pt / portugalactive2026 (MUDA a password após o 1º login)')

    # ---- clusters (308 concelhos) ----
    cur.execute("SELECT COUNT(*) FROM clusters")
    if cur.fetchone()[0] == 0:
        for concelho, macro in CONCELHO_NUTS2.items():
            estado = CONCELHO_ESTADO.get(concelho, 'Sem presença')
            cur.execute(
                "INSERT INTO clusters (macro_regiao, concelho, estado) VALUES (?,?,?)",
                (macro, concelho, estado)
            )
        print(f'{len(CONCELHO_NUTS2)} concelhos carregados.')

    concelho_to_cluster_id = {row[1]: row[0] for row in cur.execute("SELECT id, concelho FROM clusters")}

    # ---- cleaning types ----
    cur.execute("SELECT COUNT(*) FROM cleaning_types")
    if cur.fetchone()[0] == 0:
        for code, label, desc, guest_req, guesty_sync, ordem in CLEANING_TYPES:
            cur.execute(
                "INSERT INTO cleaning_types (code, label, descricao, guest_requested, guesty_sync, ordem) VALUES (?,?,?,?,?,?)",
                (code, label, desc, guest_req, guesty_sync, ordem)
            )
        print(f'{len(CLEANING_TYPES)} tipos de limpeza carregados.')
    checkin_out_id = cur.execute("SELECT id FROM cleaning_types WHERE code='checkin_out'").fetchone()[0]

    # ---- propriedades + custos internos + fornecedores + preços ----
    data = load_json('scheduler_data.json')

    cur.execute("SELECT COUNT(*) FROM properties")
    if cur.fetchone()[0] == 0:
        for p in data['properties']:
            cluster_id = concelho_to_cluster_id.get(p['concelho'])
            cur.execute(
                """INSERT INTO properties (codigo_pa, nick, titulo, tipo, tipologia, tier, morada, cluster_id,
                   distrito, subcluster) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (p['codigo'] or None, p['nick'], p['titulo'], p['tipo'], p['tipologia'], p['tier'],
                 p['morada'], cluster_id, p['distrito'], p['subcluster'])
            )
        print(f"{len(data['properties'])} propriedades carregadas.")

    nick_to_property_id = {row[1]: row[0] for row in cur.execute("SELECT id, nick FROM properties")}
    titulo_to_property_id = {row[1]: row[0] for row in cur.execute("SELECT id, titulo FROM properties")}

    # equipa interna como "fornecedor" tipo=interno
    cur.execute("SELECT COUNT(*) FROM suppliers WHERE nome='Equipa Interna'")
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO suppliers (nome, tipo, area_atuacao, estado) VALUES (?,?,?,?)",
            ('Equipa Interna', 'interno', 'Todos os concelhos', 'Activo')
        )
    internal_supplier_id = cur.execute("SELECT id FROM suppliers WHERE nome='Equipa Interna'").fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM supplier_pricing WHERE supplier_id=?", (internal_supplier_id,))
    if cur.fetchone()[0] == 0:
        for i in data['internal']:
            prop_id = titulo_to_property_id.get(i['nome'])
            if not prop_id:
                continue
            preco = (i['out_in_cost'] or 0) + (i['mileage_amount'] if i['mileage'] else 0)
            notas = f"Inclui deslocação ({i['mileage_km']}km)" if i['mileage'] else ''
            cur.execute(
                """INSERT INTO supplier_pricing (supplier_id, property_id, cleaning_type_id, preco, estado, notas)
                   VALUES (?,?,?,?,?,?)""",
                (internal_supplier_id, prop_id, checkin_out_id, round(preco, 2), 'Custo interno', notas)
            )
        print(f"{len(data['internal'])} custos internos carregados.")

    cur.execute("SELECT COUNT(*) FROM suppliers WHERE tipo='externo'")
    if cur.fetchone()[0] == 0:
        for s in data['external_suppliers']:
            if s['nome'] == 'Daniela Santos':
                continue  # substituída pela proposta detalhada "Daniela e Sónia"
            cur.execute(
                """INSERT INTO suppliers (nome, tipo, area_atuacao, estado, capacidade_dia, preco_hora, observacoes)
                   VALUES (?,?,?,?,?,?,?)""",
                (s['nome'], 'externo', ', '.join(s['area_atuacao']), s['estado'], s['capacidade'],
                 s['preco_hora'], s['observacoes'])
            )
            supplier_id = cur.lastrowid
            for tipologia, preco in s['precos'].items():
                cur.execute(
                    "INSERT INTO supplier_pricing (supplier_id, tipologia, cleaning_type_id, preco) VALUES (?,?,?,?)",
                    (supplier_id, tipologia, checkin_out_id, preco)
                )
        # fornecedor "Daniela e Sónia" com preços específicos por propriedade
        cur.execute(
            """INSERT INTO suppliers (nome, tipo, area_atuacao, estado) VALUES (?,?,?,?)""",
            ('Daniela e Sónia', 'externo', 'Viana do Castelo, Fafe, Guimarães, Delães', 'Por confirmar')
        )
        ds_id = cur.lastrowid
        for d in data['daniela_sonia']:
            prop_id = nick_to_property_id.get(d['nick'])
            if not prop_id:
                continue
            cur.execute(
                """INSERT INTO supplier_pricing (supplier_id, property_id, cleaning_type_id, preco, estado, notas)
                   VALUES (?,?,?,?,?,?)""",
                (ds_id, prop_id, checkin_out_id, d['preco'], d['estado'], d['notas'])
            )
        print(f"{len(data['external_suppliers'])} fornecedores externos + Daniela e Sónia carregados.")

    # backup supplier sugerido por omissão: North Clean como reserva da Equipa Interna (exemplo — ajustável em Settings)
    north = cur.execute("SELECT id FROM suppliers WHERE nome='North Clean'").fetchone()
    if north:
        cur.execute("UPDATE suppliers SET fornecedor_reserva_id=? WHERE nome='Equipa Interna'", (north[0],))

    # ---- SLA rules de exemplo ----
    cur.execute("SELECT COUNT(*) FROM sla_rules")
    if cur.fetchone()[0] == 0:
        for supplier_id, metric, desc, limite, penal in SLA_RULES:
            cur.execute(
                "INSERT INTO sla_rules (supplier_id, metric, descricao, limite, penalizacao) VALUES (?,?,?,?,?)",
                (supplier_id, metric, desc, limite, penal)
            )
        print(f'{len(SLA_RULES)} regras de SLA globais carregadas (aplicam-se a todos os fornecedores).')

    conn.commit()
    conn.close()
    print('Seed concluído:', DB_PATH)


if __name__ == '__main__':
    main()
