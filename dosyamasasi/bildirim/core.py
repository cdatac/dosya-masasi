"""Birleşme ve Devralma Bildirim Asistanı çekirdeği (cdatac/birlesme-bildirim-asistani @ c1876f6).

Saf iş mantığı: ağ, yapay zekâ, dosya yükleme, imza ya da başvuru yok.
Dosya Masası uyarlaması (değişiklikler bu başlıkta listelenir):
  * Yeni bilgi statüsü 'extracted_unreviewed': yapay zekânın belgeden çıkardığı, avukatın henüz
    incelemediği olgu. 'estimate' gibi koşullu sayılır; onay için yalnız koşullu taslak kapsamı.
  * data_class: 'synthetic' yanında 'client_confidential' (büronun kendi müvekkil verisi) kabul edilir.
"""

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import product
import hashlib
import json


STATUSES = {'documented', 'derived', 'user_statement', 'estimate', 'open', 'extracted_unreviewed'}
CONDITIONAL_STATUSES = {'user_statement', 'estimate', 'open', 'extracted_unreviewed'}
DATA_CLASSES = {'synthetic', 'client_confidential'}
SOURCE_TYPES = {'transaction_document', 'user_statement', 'public_law'}
SOURCE_STATES = {'reviewed', 'unreviewed', 'unavailable'}
PRODUCT_SCOPES = {'form_and_attachments_only', 'conditional_notifiability_included'}


def amount(value):
    if value is None:
        return None
    if isinstance(value, (bool, float)):
        raise ValueError('Tutar tam sayı veya ondalık metin olmalı; float/bool kabul edilmez.')
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('Geçersiz tutar.') from exc
    if not result.is_finite() or result < 0:
        raise ValueError('Tutar sonlu ve negatif olmayan bir sayı olmalı.')
    return result


def serial(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else format(value, 'f')
    if isinstance(value, dict):
        return {key: serial(item) for key, item in value.items()}
    if isinstance(value, list):
        return [serial(item) for item in value]
    return value


def unique_index(items, kind):
    result = {}
    for item in items:
        if not item.get('id') or item['id'] in result:
            raise ValueError(f'{kind}: boş/tekrarlanan kimlik.')
        result[item['id']] = item
    return result


def validate_ref(ref, sources):
    if ref.get('source_id') not in sources:
        raise ValueError('Dayanak kaynak bulunamadı.')
    if not ref.get('location') or not ref.get('supporting_text'):
        raise ValueError('Dayanak konumu ve destekleyen kısa metin gerekli.')
    if sources[ref['source_id']]['kind'] == 'transaction_document':
        page = ref.get('page')
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise ValueError('Belge dayanağında pozitif sayfa numarası gerekli.')


def validate_case(case):
    if case.get('schema_version') != 1 or case.get('data_class') not in DATA_CLASSES:
        raise ValueError('Şema v1 ve tanımlı veri sınıfı gerekir.')
    date.fromisoformat(case['as_of'])
    sources = unique_index(case['sources'], 'Kaynak')
    facts = unique_index(case['facts'], 'Olgu')
    parties = unique_index(case['parties'], 'Taraf')
    groups = unique_index(case['economic_units'], 'Ekonomik bütünlük')
    if case.get('product_scope_decision') not in PRODUCT_SCOPES:
        raise ValueError('Geçersiz ürün kapsam kararı.')
    if not case.get('control_scenarios'):
        raise ValueError('En az bir açık kontrol senaryosu gerekli.')
    for source in sources.values():
        if source.get('kind') not in SOURCE_TYPES or source.get('state') not in SOURCE_STATES:
            raise ValueError('Geçersiz kaynak statüsü.')
        if not source.get('version') or not source.get('date'):
            raise ValueError('Kaynak tarihi ve sürümü gerekli.')
        date.fromisoformat(source['date'])
    for fact in facts.values():
        if fact.get('status') not in STATUSES:
            raise ValueError('Geçersiz bilgi statüsü.')
        if not fact.get('subject') or not fact.get('field'):
            raise ValueError('Olgu konusu ve alanı gerekli.')
        if fact['status'] == 'open' and fact.get('value') is not None:
            raise ValueError('Açık bilgiye tutar/olgu atanamaz.')
        if fact['status'] != 'open' and not fact.get('refs'):
            raise ValueError('Önemli bilgi kaynaksız kaydedilemez.')
        for ref in fact.get('refs', []):
            validate_ref(ref, sources)
        if fact['status'] == 'documented' and not any(
            sources[r['source_id']]['kind'] == 'transaction_document'
            and sources[r['source_id']]['state'] == 'reviewed' for r in fact['refs']
        ):
            raise ValueError('Kullanıcı açıklaması tek başına belgeli olgu olamaz.')
        if fact['status'] == 'derived':
            inputs = fact.get('derived_from_fact_ids', [])
            if not fact.get('derivation') or not inputs or any(i not in facts or i == fact['id'] for i in inputs):
                raise ValueError('Türetilmiş bilgi için formül ve geçerli girdi olguları gerekir.')
            if not any(sources[r['source_id']]['kind'] == 'transaction_document'
                       and sources[r['source_id']]['state'] == 'reviewed' for r in fact['refs']):
                raise ValueError('Türetilmiş bilgi incelenmiş işlem belgesine dayanmalı.')
        if fact['status'] == 'extracted_unreviewed' and not fact.get('refs'):
            raise ValueError('Belgeden çıkarılan olgunun belge dayanağı gerekir.')
        if fact.get('independently_verified'):
            if fact['status'] != 'documented':
                raise ValueError('Beyan, tahmin veya açık bilgi bağımsız teyitli olamaz.')
            confirmed = fact.get('confirmed_by', [])
            assigned_reviewer = case.get('roles', {}).get('reviewer')
            if not confirmed or not assigned_reviewer or fact.get('reviewer') != assigned_reviewer:
                raise ValueError('Bağımsız teyit için belge ve gözden geçiren gerekir.')
            for ref in confirmed:
                validate_ref(ref, sources)
                source = sources[ref['source_id']]
                if source['kind'] != 'transaction_document' or source['state'] != 'reviewed':
                    raise ValueError('Bağımsız teyit yalnız incelenmiş işlem belgesine dayanabilir.')
        if fact.get('unit') == 'TL':
            amount(fact.get('value'))
        if fact.get('supersedes') and fact['supersedes'] not in facts:
            raise ValueError('Önceki kayıt bulunamadı.')
    for group in groups.values():
        if group.get('party_id') not in parties:
            raise ValueError('Ekonomik bütünlüğün işlem tarafı bulunamadı.')
        component_ids = [c['id'] for c in group['components']]
        if len(set(component_ids)) != len(component_ids):
            raise ValueError('Ekonomik bütünlükte aynı birim iki kez sayılmış.')
        for component in group['components']:
            for key in ('tr_fact', 'world_fact'):
                if component.get(key) not in facts:
                    raise ValueError('Ciro girdisi bulunamadı.')
                if facts[component[key]].get('unit') != 'TL':
                    raise ValueError('Ciro girdisi TL olmalı.')
                if facts[component[key]].get('geography') != ('TR' if key=='tr_fact' else 'world'):
                    raise ValueError('Türkiye/dünya ciro girdileri karıştırılamaz.')
                if facts[component[key]].get('year') != case['turnover_year']:
                    raise ValueError('Ciro dönemi uyuşmuyor.')
            mode = component.get('allocation', 'full')
            if mode not in {'full', 'shared', 'exclude'}:
                raise ValueError('Geçersiz ciro atıf yöntemi.')
            if mode == 'shared':
                owners = component.get('control_holders', [])
                if len(set(owners)) < 2 or len(set(owners)) != len(owners):
                    raise ValueError('Ortak yönetim için farklı kontrol sahipleri gerekli.')
            if not component.get('rationale'):
                raise ValueError('Kapsam/atıf gerekçesi gerekli.')
            choices = component.get('allocation_options') or [mode]
            rationales = component.get('allocation_rationales', {})
            if len(choices) > 1 and (set(rationales) != set(choices) or
                                     any(not rationales[choice] for choice in choices)):
                raise ValueError('Her ciro atıf alternatifi için ayrı gerekçe gerekli.')
            preferred = component.get('preferred_allocation')
            if preferred:
                statement_id = component.get('preferred_allocation_fact_id')
                if preferred not in choices or statement_id not in facts:
                    raise ValueError('Tercih edilen atıf ve kullanıcı beyanı dayanağı gerekli.')
                statement = facts[statement_id]
                if statement.get('status') != 'user_statement' or statement.get('subject') != component['id']:
                    raise ValueError('Atıf tercihi aynı bileşene ait kullanıcı beyanına dayanmalı.')
        for option in group.get('elimination_options', []):
            for key in ('tr_fact', 'world_fact'):
                if option.get(key) not in facts or facts[option[key]].get('unit') != 'TL':
                    raise ValueError('Eliminasyon için kaynaklı TL girdisi gerekli.')
                if facts[option[key]].get('year') != case['turnover_year']:
                    raise ValueError('Eliminasyon dönemi uyuşmuyor.')
            if option.get('tr_fact') == option.get('world_fact') and not option.get('geography_assumption'):
                raise ValueError('Tek eliminasyon tutarının TR ve dünyada kullanımı açık varsayım gerektirir.')
    scenarios = unique_index(case['control_scenarios'], 'Kontrol senaryosu')
    for scenario in scenarios.values():
        if scenario.get('kind') not in {'single', 'joint', 'no_change'}:
            raise ValueError('Geçersiz kontrol türü.')
        selected = scenario.get('economic_unit_ids', [])
        if len(set(selected)) != len(selected) or any(g not in groups for g in selected):
            raise ValueError('İlgili teşebbüs seti eksik veya çift sayım içeriyor.')
        if scenario.get('target_unit_id') not in selected:
            raise ValueError('Devre konu ekonomik birim senaryoda yer almalı.')
        if not scenario.get('conditions') or not scenario.get('right_fact_ids'):
            raise ValueError('Kontrol senaryosunun koşulu ve hak dayanakları gerekli.')
        if any(f not in facts for f in scenario['right_fact_ids']):
            raise ValueError('Kontrol hakkı kaydı bulunamadı.')
    for conflict in case.get('conflicts', []):
        ids = conflict.get('fact_ids', [])
        if len(ids) < 2 or any(f not in facts for f in ids):
            raise ValueError('Çelişkinin iki dayanağı gerekli.')
        records = [facts[f] for f in ids]
        keys = {(f['subject'], f['field'], f.get('period'), f.get('basis')) for f in records}
        if len(keys) != 1:
            raise ValueError('Farklı dönem/kapsam/veri tanımı otomatik çelişki sayılamaz.')
        if conflict.get('state') not in {'open', 'explained_by_statement', 'resolved_by_document'}:
            raise ValueError('Geçersiz çelişki inceleme durumu.')
        if conflict['state'] != 'open':
            resolution = facts.get(conflict.get('resolution_fact_id'))
            if not resolution:
                raise ValueError('Çelişki açıklamasının kaynaklı kaydı gerekli.')
            if conflict['state'] == 'resolved_by_document' and not resolution.get('independently_verified'):
                raise ValueError('Beyan çelişkiyi belgeyle kapatamaz.')
    for field in case.get('form_fields', []):
        if field.get('status') not in {'draft', 'conditional', 'open'}:
            raise ValueError('Geçersiz taslak alan statüsü.')
        if field['status'] != 'open' and not field.get('fact_ids'):
            raise ValueError('Taslak alanına dayanak gerekli.')
        if any(f not in facts for f in field.get('fact_ids', [])):
            raise ValueError('Taslak dayanağı bulunamadı.')
    questions = list(unique_index(case.get('questions', []), 'Soru'))
    expected_questions = [f'S-{index:02d}' for index in range(1, len(questions)+1)]
    if questions != expected_questions:
        raise ValueError('Soru kimlikleri S-01 ile başlayan kesintisiz sırada olmalı.')
    review_ids = set()
    for event in case.get('review_events', []):
        validate_review_event(case, event, facts)
        if event['id'] in review_ids:
            raise ValueError('İnceleme kimliği tekrar kullanılamaz.')
        review_ids.add(event['id'])
    return True


def add_statement(case, statement):
    """Append only; the caller gets a new case, original evidence remains intact."""
    updated = deepcopy(case)
    if statement.get('status') not in {'user_statement', 'estimate', 'open'}:
        raise ValueError('Bu işlem yalnız beyan/tahmin/açık kayıt ekler.')
    if statement.get('independently_verified') or statement.get('confirmed_by') or statement.get('reviewer'):
        raise ValueError('Beyan ekleme işlemi bağımsız teyit veya gözden geçiren atayamaz.')
    updated['facts'].append(deepcopy(statement))
    validate_case(updated)
    return updated


def review_digest(case):
    content={k:v for k,v in case.items() if k!='review_events'}
    return hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()


def validate_review_event(case, event, facts=None):
    role = event.get('role')
    actor = case.get('roles', {}).get(role)
    if role not in {'preparer','reviewer','authorized_notifier'} or not actor or actor != event.get('actor'):
        raise ValueError('İnceleme kaydı atanmış rol ve kişiyle eşleşmeli.')
    if event.get('decision') not in {'approved','needs_revision'} or not event.get('id') or not event.get('scope'):
        raise ValueError('İnceleme kimliği, kapsamı ve açık karar gerekir.')
    facts = facts or unique_index(case['facts'], 'Olgu')
    target_ids = event.get('fact_ids', [])
    if not target_ids or any(f not in facts for f in target_ids):
        raise ValueError('İncelenen olgu kimlikleri gerekli.')
    if event['decision'] == 'approved' and any(facts[f]['status'] in CONDITIONAL_STATUSES for f in target_ids):
        if event.get('scope') != 'conditional_draft':
            raise ValueError('Açık/beyana dayalı bilgi yalnız koşullu taslak kapsamında onaylanabilir.')
    digest = event.get('reviewed_case_sha256', '')
    if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest.lower()):
        raise ValueError('İnceleme kaydında geçerli vaka özeti gerekir.')


def record_review(case, event):
    """Human review events are supplied explicitly; no identity is invented."""
    updated = deepcopy(case)
    if any(e['id']==event['id'] for e in updated.get('review_events',[])):
        raise ValueError('İnceleme kimliği tekrar kullanılamaz.')
    recorded=deepcopy(event)
    recorded['reviewed_case_sha256']=review_digest(case)
    validate_review_event(case, recorded)
    updated.setdefault('review_events', []).append(recorded)
    validate_case(updated)
    return updated


def sum_known(values):
    known = sum((v for v in values if v is not None), Decimal(0))
    return (known if all(v is not None for v in values) else None), known


def group_variants(group, facts):
    alternatives = []
    for component in group['components']:
        choices = component.get('allocation_options') or [component.get('allocation', 'full')]
        for mode in choices:
            if mode not in {'full', 'shared', 'exclude'}:
                raise ValueError('Geçersiz atıf alternatifi.')
            if mode == 'shared' and (len(set(component.get('control_holders', []))) < 2 or
                                    len(set(component.get('control_holders', []))) != len(component.get('control_holders', []))):
                raise ValueError('Ortak yönetimin kontrol sahipleri eksik.')
        alternatives.append(choices)
    result = []
    for modes in product(*alternatives):
        for elimination in group.get('elimination_options') or [{'id': 'NONE'}]:
            tr_values, world_values, trace, assumptions = [], [], [], []
            for component, mode in zip(group['components'], modes):
                tr, world = (amount(facts[component[k]].get('value')) for k in ('tr_fact', 'world_fact'))
                divisor = Decimal(len(set(component.get('control_holders', [])))) if mode == 'shared' else Decimal(1)
                if mode == 'exclude':
                    tr = world = Decimal(0)
                elif mode == 'shared':
                    tr = tr / divisor if tr is not None else None
                    world = world / divisor if world is not None else None
                tr_values.append(tr)
                world_values.append(world)
                rationale = component.get('allocation_rationales', {}).get(mode, component['rationale'])
                trace.append({'component': component['id'], 'mode': mode,
                              'divisor': divisor, 'tr': tr, 'world': world,
                              'fact_ids': [component['tr_fact'], component['world_fact']],
                              'rationale': rationale})
                assumptions.append(rationale)
            tr, tr_lower = sum_known(tr_values)
            world, world_lower = sum_known(world_values)
            e_tr = amount(facts[elimination['tr_fact']]['value']) if 'tr_fact' in elimination else Decimal(0)
            e_world = amount(facts[elimination['world_fact']]['value']) if 'world_fact' in elimination else Decimal(0)
            if e_tr is None or e_world is None:
                tr = world = None
                tr_lower = world_lower = Decimal(0)
            else:
                tr = tr-e_tr if tr is not None else None
                world = world-e_world if world is not None else None
                tr_lower = max(Decimal(0), tr_lower-e_tr)
                world_lower = max(Decimal(0), world_lower-e_world)
            if any(v is not None and v < 0 for v in [tr, world]):
                raise ValueError('Eliminasyon satıştan büyük; negatif ciro üretilemez.')
            if tr is not None and world is not None and world < tr:
                raise ValueError('Dünya cirosu Türkiye cirosundan küçük olamaz.')
            if elimination.get('rationale'):
                assumptions.append(elimination['rationale'])
            if elimination.get('geography_assumption'):
                assumptions.append(elimination['geography_assumption'])
            ids = [i for row in trace for i in row['fact_ids']]
            elimination_ids = list(dict.fromkeys(
                elimination[k] for k in ('tr_fact', 'world_fact') if k in elimination
            ))
            ids += elimination_ids
            matches_statement = any(c.get('preferred_allocation') for c in group['components']) and all(
                not c.get('preferred_allocation') or c['preferred_allocation'] == mode
                for c, mode in zip(group['components'], modes)
            )
            statement_fact_ids = list(dict.fromkeys(
                c['preferred_allocation_fact_id'] for c, mode in zip(group['components'], modes)
                if matches_statement and c.get('preferred_allocation') == mode
            ))
            ids += statement_fact_ids
            result.append({'id': group['id']+'|'+elimination['id']+'|'+','.join(modes),
                           'economic_unit_id': group['id'], 'tr': tr,'world': world,
                           'tr_known_minimum': tr_lower,'world_known_minimum': world_lower,
                           'elimination_id': elimination['id'], 'allocations': list(modes),
                           'trace': trace, 'elimination': {'tr': e_tr,'world': e_world,'fact_ids': elimination_ids},
                           'fact_ids': list(dict.fromkeys(ids)), 'assumptions': assumptions,
                           'information_statuses':sorted({facts[f]['status'] for f in ids}),
                           'matches_user_statement': matches_statement,
                           'statement_fact_ids': statement_fact_ids,
                           'statement_evidence': [
                               {'fact_id': f, 'status': facts[f]['status'], 'value': facts[f].get('value'),
                                'refs': facts[f].get('refs', [])} for f in statement_fact_ids
                           ],
                           'preferred_by_statement': False})
    statement_matches = [row for row in result if row['matches_user_statement']]
    if len(statement_matches) == 1:
        statement_matches[0]['preferred_by_statement'] = True
    return result


def tri_and(a, b):
    return False if False in (a,b) else (True if a is True and b is True else None)


def tri_or(a, b):
    return True if True in (a,b) else (False if a is False and b is False else None)


def threshold_test(rows, target_id, rules):
    total, known = sum_known([r['tr'] for r in rows])
    total_test = total > rules['tr_total'] if total is not None else (True if known > rules['tr_total'] else None)
    count = sum(r['tr'] is not None and r['tr'] > rules['tr_each'] for r in rows)
    missing_count = sum(r['tr'] is None for r in rows)
    each_test = True if count >= 2 else (False if count+missing_count < 2 else None)
    a = tri_and(total_test, each_test)
    target = next(r for r in rows if r['economic_unit_id'] == target_id)
    target_test = None if target['tr'] is None else target['tr'] > rules['target_tr']
    others = [r for r in rows if r['economic_unit_id'] != target_id]
    world_test = True if any(r['world'] is not None and r['world'] > rules['other_world'] for r in others) else (
        None if any(r['world'] is None for r in others) else False)
    b = tri_and(target_test, world_test)
    deficit = max(Decimal(0), rules['tr_total']-known) if missing_count else None
    return {'tr_total':total,'tr_known_minimum':known,'at_least_two_over_each':each_test,
            'a_total':total_test,'a':a,'b':b,'notifiable_under_assumptions':tri_or(a,b),
            'unknown_TR_required_strictly_above':deficit}


def rule_gate(case, registry):
    as_of = date.fromisoformat(case['as_of'])
    record = registry['general_thresholds']
    checked = date.fromisoformat(record['verified_on'])
    valid = date.fromisoformat(record['valid_from']) <= as_of <= checked
    valid = valid and (not record.get('valid_to') or as_of <= date.fromisoformat(record['valid_to']))
    valid = valid and record.get('primary_source_verified') is True
    if not valid:
        return None, 'Hukuk kaynağı bu tarih için doğrulanmamış; hesaplar devam eder, eşik sonucu üretilmez.'
    if case.get('transaction_type') != 'acquisition' or case.get('technology_status') != 'not_applicable':
        return None, 'Bu pilotta işlem türü/teknoloji istisnası için uygun doğrulanmış kural yok.'
    rules = {k:amount(record[k]) for k in ['tr_total','tr_each','target_tr','other_world']}
    return rules, None


def evaluate(case, registry, product_scope='form_and_attachments_only'):
    validate_case(case)
    if product_scope not in PRODUCT_SCOPES:
        raise ValueError('Geçersiz güvenilir ürün kapsam yapılandırması.')
    facts = unique_index(case['facts'], 'Olgu')
    groups = unique_index(case['economic_units'], 'Ekonomik bütünlük')
    sources = unique_index(case['sources'], 'Kaynak')
    variants = {g:group_variants(group,facts) for g,group in groups.items()}
    matrix = []
    sensitivity = []
    notifiability_enabled = product_scope == 'conditional_notifiability_included'
    rule_warning = None
    if notifiability_enabled:
        rules, rule_warning = rule_gate(case, registry)
        for scenario in case['control_scenarios']:
            for selected in product(*(variants[g] for g in scenario['economic_unit_ids'])):
                decision = threshold_test(list(selected),scenario['target_unit_id'],rules) if rules else {
                    'notifiable_under_assumptions':None,'a':None,'b':None}
                if scenario['kind'] == 'no_change':
                    decision['notifiable_under_assumptions'] = False
                ids = list(dict.fromkeys(scenario['right_fact_ids']+[f for r in selected for f in r['fact_ids']]))
                matrix.append({'scenario':scenario['id'], 'kind':scenario['kind'],
                               'conditions':scenario['conditions'], 'economic_unit_ids':scenario['economic_unit_ids'],
                               'group_variant_ids':[r['id'] for r in selected], **decision,
                               'information_statuses':sorted({facts[f]['status'] for f in ids}),
                               'fact_ids':ids,'result_status':'conditional',
                               'requires_human_review':True})
                if rules and case.get('target_turnover_sensitivity'):
                    setting = case['target_turnover_sensitivity']
                    delta = amount(facts[setting['delta_fact_id']]['value'])
                    changed = deepcopy(list(selected))
                    target = next(r for r in changed if r['economic_unit_id']==scenario['target_unit_id'])
                    if delta is not None and target['tr'] is not None:
                        target['tr'] += delta
                        target['world'] = target['world']+delta if target['world'] is not None else None
                        sensitivity.append({'scenario':scenario['id'],'group_variant_ids':[r['id'] for r in selected],
                                            'assumption':setting['assumption'],'delta_fact_id':setting['delta_fact_id'],
                                            **threshold_test(changed,scenario['target_unit_id'],rules),
                                            'result_status':'sensitivity_only'})
    issues = []
    for gap in case.get('questions', []):
        issue = deepcopy(gap)
        effect_pairs = []
        if notifiability_enabled and gap.get('variant_axis') == 'elimination':
            grouped = {}
            for row in matrix:
                key=(row['scenario'],tuple('|'.join([v.split('|')[0],v.split('|')[2]]) for v in row['group_variant_ids']))
                previous=grouped.get(key)
                if previous and previous['notifiable_under_assumptions'] != row['notifiable_under_assumptions']:
                    effect_pairs.append({'scenario':row['scenario'], 'before':previous['group_variant_ids'],
                                         'after':row['group_variant_ids'],
                                         'before_result':previous['notifiable_under_assumptions'],
                                         'after_result':row['notifiable_under_assumptions']})
                grouped[key]=row
            issue['affects_decision']=bool(effect_pairs)
            issue['effect_evidence']=effect_pairs
        issue['priority'] = 1 if gap.get('affects_form') else (2 if gap.get('affects_control') else 3)
        issues.append(issue)
    issues.sort(key=lambda q:(q['priority'],q['id']))
    form = deepcopy(case.get('form_fields', []))
    for field in form:
        field['evidence'] = []
        for fact_id in field.get('fact_ids', []):
            fact = facts[fact_id]
            evidence = {'fact_id':fact_id, 'value':fact.get('value'), 'status':fact['status'],
                        'refs':fact.get('refs', [])}
            if fact['status'] == 'derived':
                evidence['derivation'] = fact['derivation']
                evidence['derived_from_fact_ids'] = fact['derived_from_fact_ids']
                evidence['derived_inputs'] = [
                    {'fact_id':source_id, 'value':facts[source_id].get('value'),
                     'status':facts[source_id]['status'], 'refs':facts[source_id].get('refs', [])}
                    for source_id in fact['derived_from_fact_ids']
                ]
            field['evidence'].append(evidence)
        if field['status'] == 'draft' and any(facts[i]['status'] in CONDITIONAL_STATUSES
                                               for i in field.get('fact_ids',[])):
            field['status'] = 'conditional'
        if field.get('economic_unit_id'):
            field['computed_variants']=deepcopy(variants[field['economic_unit_id']])
    form_verified = registry.get('form',{}).get('content_verified') is True
    # Form mapping is deliberately outside this first core.
    investment = None
    if case.get('investment_review'):
        record = case['investment_review']
        threshold = amount(facts[record['veto_fact']]['value'])
        years = [amount(facts[i]['value']) for i in record['annual_fact_ids']]
        investment = {'veto_threshold':threshold,'annual_investments':years,
                      'above_all_observed_years':None if threshold is None or None in years else all(threshold>v for v in years),
                      'interpretation':'Yatırım düzeyiyle kıyas insan incelemesine sunulur; kesin kontrol sınıflandırması değildir.',
                      'fact_ids':[record['veto_fact']]+record['annual_fact_ids']}
    attachments = []
    for source in sources.values():
        if source['kind'] != 'transaction_document':
            continue
        item = {k:source.get(k) for k in ('id','version','date','state','path','sha256','confidentiality')}
        item.update({'kind':'existing_document',
                     'check_status':'available_reviewed' if source['state']=='reviewed' else 'review_required'})
        attachments.append(item)
    for question in issues:
        for index, requested in enumerate(question.get('evidence_needed', []), start=1):
            attachments.append({'id':f"REQ-{question['id']}-{index}",'kind':'requested_document',
                                'check_status':'missing','requested_item':requested,
                                'question_id':question['id'],'priority':question['priority'],
                                'conflict_id':question.get('conflict_id')})
    readiness = {'topic_count':len(form),
                 'draft_topics':sum(f['status']=='draft' for f in form),
                 'conditional_topics':sum(f['status']=='conditional' for f in form),
                 'open_topics':sum(f['status']=='open' for f in form),
                 'open_questions':len(issues),
                 'missing_requested_documents':sum(a['check_status']=='missing' for a in attachments),
                 'official_form_mapping_verified':form_verified,
                 'ready_for_human_review':False}
    preparation_workspace = {'topic_draft':deepcopy(form),
                             'open_questions':deepcopy(issues),
                             'attachment_checklist':deepcopy(attachments),
                             'readiness':readiness}
    warnings = [rule_warning] if rule_warning else []
    if not notifiability_enabled:
        warnings.append('İlk sürüm bildirime tabilik sonucu üretmez; ciro ve kontrol verileri yalnız form/ek hazırlığı için düzenlenir.')
    if not form_verified:
        warnings.append('Güncel resmî form içeriği doğrulanmadı; çıktı konu bazlı çalışma taslağıdır.')
    review_events = [{**deepcopy(e),'still_current':e.get('reviewed_case_sha256')==review_digest(case),
                      'approval_effective':False}
                     for e in case.get('review_events',[])]
    review_integrity = {
        'status':'identity_unverified' if review_events else 'no_review_recorded',
        'identity_assurance':'none',
        'authenticated':False,
        'approval_effective':False,
    }
    return serial({'case_id':case['id'],'schema_version':1,'as_of':case['as_of'],
                   'product_scope_decision':product_scope,
                   'notifiability_module':{'enabled':notifiability_enabled,
                                            'status':'enabled' if notifiability_enabled else 'excluded_from_first_release'},
                   'capabilities':{'prepare_review_package':True,'assess_notifiability':notifiability_enabled,
                                   'official_submission':False,'signature':False,
                                   'core_performs_external_AI_transfer':False,
                                   'real_data_external_AI_policy_defined':False},
                   'group_variants':variants,'decision_matrix':matrix,'facts':deepcopy(case['facts']),
                   'target_turnover_sensitivity':sensitivity,
                   'conflicts':deepcopy(case.get('conflicts',[])), 'questions':issues,
                   'form_draft':form,'form_completeness':'not_verified', 'attachments':attachments,
                   'preparation_workspace':preparation_workspace,
                   'investment_review':investment, 'roles':deepcopy(case.get('roles',{})),
                    'review_events':review_events,
                    'review_integrity':review_integrity,
                   'review_status':'awaiting_human_review','warnings':warnings,
                   'legal_registry':{'version':registry.get('registry_version'),
                                     'sha256':hashlib.sha256(json.dumps(registry,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()},
                   'legal_basis':deepcopy(registry['general_thresholds']['refs']),
                   'timing':{'human_preparation_seconds':None,'human_review_seconds':None}})
