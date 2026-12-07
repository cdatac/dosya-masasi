from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest

# Birleşme ve Devralma Bildirim Asistanı'nın kabul testleri (cdatac/birlesme-bildirim-asistani @ c1876f6),
# Dosya Masası'na alınan çekirdeğe karşı çalıştırılır. MCP, CLI ve kaynak dosya hash testleri o depoya
# özgü olduğu için burada atlanır.
import pytest
from dosyamasasi.bildirim.core import (add_statement, amount, evaluate, record_review,
                                       threshold_test, validate_case)

ROOT=Path(__file__).resolve().parent
WORKSPACE=ROOT
REGISTRY=ROOT/'merger_core_examples'/'legal_registry_2026-10-12.json'   # kabul testleri o tarihteki kayda göre yazıldı

def _skip(*a, **k):
    pytest.skip('özgün depoya özgü (MCP/CLI/kaynak dosyası)')
list_synthetic_cases=prepare_synthetic_case=read_preparation_section=check_source_files=readable=_skip
M=1_000_000


def load(name):
    return json.loads((ROOT/'merger_core_examples'/name).read_text(encoding='utf-8'))


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.registry=json.loads(REGISTRY.read_text(encoding='utf-8'))
        self.a1=load('T002-A1.json')
        self.a2=load('T002-A2.json')

    def run_case(self, case, notifiability=False):
        prepared=deepcopy(case)
        scope='conditional_notifiability_included' if notifiability else 'form_and_attachments_only'
        return evaluate(prepared,self.registry,product_scope=scope)

    def test_MCP_lists_only_allowlisted_synthetic_cases(self):
        result=list_synthetic_cases()
        self.assertEqual([row['case_id'] for row in result['cases']],['T001','T002-A1','T002-A2'])
        self.assertTrue(all(row['data_class']=='synthetic' for row in result['cases']))

    def test_MCP_prepares_first_release_workspace_without_submission(self):
        result=prepare_synthetic_case('T002-A2')
        self.assertEqual(result['product_scope_decision'],'form_and_attachments_only')
        self.assertFalse(result['capabilities']['assess_notifiability'])
        self.assertFalse(result['capabilities']['official_submission'])
        self.assertEqual(result['delivery_context'],{
            'transport':'local_stdio_mcp','tool_output_delivered_to_client':True,
            'data_class':'synthetic','real_data_external_AI_policy_defined':False})
        self.assertEqual(result['preparation_workspace']['readiness']['open_questions'],5)

    def test_MCP_rejects_unknown_case_and_section(self):
        with self.assertRaisesRegex(ValueError,'Bilinmeyen kurgusal vaka'):
            prepare_synthetic_case('../T001')
        with self.assertRaisesRegex(ValueError,'Bilinmeyen bölüm'):
            read_preparation_section('T001','facts')

    def test_T002_AI_input_policy_excludes_evaluator_material(self):
        policy=json.loads((WORKSPACE/'output/TEST-002/AI_GIRDI_POLITIKASI.json').read_text(encoding='utf-8'))
        self.assertEqual(policy['default_action'],'deny')
        for case in (self.a1,self.a2):
            allowed=set(policy['profiles'][case['id']]['allowed_input_files'])
            sources={Path(row['path']).relative_to('output/TEST-002').as_posix()
                     for row in case['sources']}
            self.assertEqual(allowed,sources)
            self.assertTrue(allowed.isdisjoint(policy['evaluator_only_files']))

    def test_T001_preserved_business_result(self):
        result=self.run_case(load('T001.json'),notifiability=True)
        self.assertEqual(result['group_variants']['atlas'][0]['tr'],2100*M)
        self.assertEqual(result['group_variants']['atlas'][0]['world'],2400*M)
        self.assertEqual(result['group_variants']['nova'][0]['tr'],1300*M)
        self.assertEqual(result['group_variants']['nova'][0]['world'],1400*M)
        row=result['decision_matrix'][0]
        self.assertEqual(row['economic_unit_ids'],['atlas','nova'])
        self.assertEqual(row['tr_total'],3400*M)
        self.assertTrue(row['a'])
        self.assertFalse(row['b'])

    def test_T001_T002_original_files_unchanged(self):
        snapshot=load('preserved_hashes.json')
        self.assertEqual(sum('TEST-001' in p for p in snapshot),22)
        for p,digest in snapshot.items():
            with self.subTest(path=p):
                self.assertEqual(hashlib.sha256((WORKSPACE/p.replace('\\','/')).read_bytes()).hexdigest(),digest)

    def test_T002_all_four_turnover_variants(self):
        result=self.run_case(self.a1)
        values={(r['elimination_id'],r['allocations'][1]):(r['tr'],r['world']) for r in result['group_variants']['tarvel']}
        self.assertEqual(values,{('T1','full'):(2010*M,2390*M),('T1','shared'):(1860*M,2240*M),
                                 ('T2','full'):(2090*M,2470*M),('T2','shared'):(1940*M,2320*M)})

    def test_T002_single_control_switch_2940_to_3020(self):
        rows=[r for r in self.run_case(self.a1,notifiability=True)['decision_matrix'] if r['scenario']=='KS-A']
        self.assertEqual({r['tr_total']:r['notifiable_under_assumptions'] for r in rows},
                         {3090*M:True,2940*M:False,3170*M:True,3020*M:True})

    def test_T002_unknown_Ovalik_is_not_zero(self):
        rows=[r for r in self.run_case(self.a1,notifiability=True)['decision_matrix'] if r['scenario']=='KS-B']
        row=next(r for r in rows if 'T1|full,shared' in r['group_variant_ids'][0])
        self.assertIsNone(row['tr_total'])
        self.assertEqual(row['tr_known_minimum'],2940*M)
        self.assertIsNone(row['notifiable_under_assumptions'])
        self.assertIsNone(row['b'])
        self.assertEqual(row['unknown_TR_required_strictly_above'],60*M)
        self.assertTrue(any(r['a'] is True and r['tr_total'] is None for r in rows))

    def test_T002_A2_approximate_shared_totals(self):
        rows=[r for r in self.run_case(self.a2,notifiability=True)['decision_matrix'] if r['scenario']=='KS-B' and 'full,shared' in r['group_variant_ids'][0]]
        self.assertEqual({r['tr_total'] for r in rows},{3840*M,3920*M})
        self.assertTrue(all('estimate' in r['information_statuses'] for r in rows))
        self.assertTrue(all(r['result_status']=='conditional' and r['requires_human_review'] for r in rows))

    def test_A2_statement_match_does_not_choose_between_open_eliminations(self):
        rows=self.run_case(self.a2)['group_variants']['tarvel']
        self.assertEqual(len(rows),4)
        self.assertEqual([r['allocations'][1] for r in rows if r['matches_user_statement']],['shared','shared'])
        self.assertFalse(any(r['preferred_by_statement'] for r in rows))
        matched=[r for r in rows if r['matches_user_statement']]
        self.assertTrue(all(r['statement_fact_ids']==['u3'] for r in matched))
        self.assertTrue(all(r['statement_evidence'][0]['status']=='user_statement' for r in matched))
        self.assertTrue(all('user_statement' in r['information_statuses'] for r in matched))

    def test_elimination_trace_fact_ids_are_unique(self):
        rows=self.run_case(self.a2)['group_variants']['tarvel']
        for row in rows:
            ids=row['elimination']['fact_ids']
            self.assertEqual(ids,list(dict.fromkeys(ids)))

    def test_derived_turnover_is_labeled_and_traced(self):
        result=self.run_case(self.a2)
        facts={f['id']:f for f in result['facts']}
        self.assertEqual(facts['tarvel_base_tr']['status'],'derived')
        self.assertEqual(facts['tarvel_base_world']['status'],'derived')
        self.assertEqual(facts['tarvel_base_tr']['derived_from_fact_ids'],['tarvel_gross_tr','tsz_tr'])
        self.assertEqual(facts['tarvel_base_world']['derived_from_fact_ids'],['tarvel_gross_world','tsz_world'])
        self.assertIn('derived',result['group_variants']['tarvel'][0]['information_statuses'])

    def test_topic_draft_exposes_complete_derived_lineage(self):
        topic=read_preparation_section('T002-A2','topic_draft')['content']
        field=next(row for row in topic if row['id']=='tarvel_turnover')
        evidence={row['fact_id']:row for row in field['evidence']}
        tr=evidence['tarvel_base_tr']
        self.assertEqual(tr['derivation'],'tarvel_gross_tr - tsz_tr')
        self.assertEqual(tr['derived_from_fact_ids'],['tarvel_gross_tr','tsz_tr'])
        self.assertEqual({row['fact_id']:row['value'] for row in tr['derived_inputs']},
                         {'tarvel_gross_tr':2270*M,'tsz_tr':300*M})
        self.assertEqual(evidence['tarvel_gross_tr']['value'],2270*M)
        self.assertEqual(evidence['tarvel_gross_world']['value'],2650*M)
        self.assertEqual(evidence['u3']['status'],'user_statement')
        self.assertEqual(evidence['u3']['value'],True)

    def test_variant_rationales_and_elimination_geography_are_explicit(self):
        rows=self.run_case(self.a2)['group_variants']['tarvel']
        full=next(r for r in rows if r['elimination_id']=='T1' and r['allocations'][1]=='full')
        shared=next(r for r in rows if r['elimination_id']=='T1' and r['allocations'][1]=='shared')
        self.assertNotEqual(full['trace'][1]['rationale'],shared['trace'][1]['rationale'])
        self.assertTrue(any('Türkiye cirosunda' in text for text in full['assumptions']))

    def test_22_million_sensitivity_is_separate(self):
        result=self.run_case(self.a1,notifiability=True)
        row=next(r for r in result['target_turnover_sensitivity'] if r['scenario']=='KS-B' and 'T1|full,shared' in r['group_variant_ids'][0])
        self.assertEqual(row['unknown_TR_required_strictly_above'],38*M)
        self.assertEqual(result['group_variants']['lavira'][0]['tr'],1080*M)
        single=[r for r in result['target_turnover_sensitivity'] if r['scenario']=='KS-A']
        self.assertEqual({r['tr_total']:r['notifiable_under_assumptions'] for r in single},
                         {3112*M:True,2962*M:False,3192*M:True,3042*M:True})

    def test_investment_veto_comparison_requires_human_review(self):
        review=self.run_case(self.a2)['investment_review']
        self.assertEqual(review['veto_threshold'],150*M)
        self.assertEqual(review['annual_investments'],[72*M,85*M,64*M])
        self.assertTrue(review['above_all_observed_years'])
        self.assertNotIn('control_conclusion',review)

    def test_real_conflicts_preserved_A1_and_A2(self):
        a1=self.run_case(self.a1)['conflicts']
        a2={r['id']:r for r in self.run_case(self.a2)['conflicts']}
        self.assertEqual(len(a1),5)
        self.assertEqual(a2['GC-1']['state'],'explained_by_statement')
        self.assertEqual(a2['GC-3']['state'],'explained_by_statement')
        self.assertEqual(a2['GC-2']['state'],'open')
        self.assertEqual(a2['UR-1']['state'],'open')
        self.assertEqual(a2['UR-2']['state'],'open')

    def test_nine_answers_retained_without_independent_verification(self):
        facts=[f for f in self.run_case(self.a2)['facts'] if f['id'].startswith('u')]
        self.assertEqual(len(facts),10)  # Answer 4 has separate TR/world facts.
        self.assertEqual({r['refs'][0]['location'] for r in facts}, {f'Soru {i}' for i in range(1,10)})
        self.assertFalse(any(f['independently_verified'] for f in facts))

    def test_form_blocking_question_precedes_nonblocking_question(self):
        questions=self.run_case(self.a2)['questions']
        ids=[q['id'] for q in questions]
        self.assertEqual(set(ids),{'S-01','S-02','S-03','S-04','S-05'})
        self.assertLess(ids.index('S-03'),ids.index('S-05'))
        q=next(q for q in questions if q['id']=='S-03')
        self.assertEqual(q['priority'],1)

    def test_form_is_source_mapped_and_never_complete(self):
        result=self.run_case(self.a2)
        self.assertEqual(result['form_completeness'],'not_verified')
        for field in result['form_draft']:
            if field['status']!='open':
                self.assertTrue(field['evidence'])
                self.assertTrue(all(f['refs'] for f in field['evidence']))
        self.assertEqual(next(f for f in result['form_draft'] if f['id']=='ovalik_turnover')['status'],'conditional')

    def test_first_release_workspace_contains_three_selected_outputs(self):
        result=self.run_case(self.a2)
        workspace=result['preparation_workspace']
        self.assertEqual(workspace['topic_draft'],result['form_draft'])
        self.assertEqual(workspace['open_questions'],result['questions'])
        self.assertTrue(all(record['refs'] for field in workspace['topic_draft']
                            for record in field['evidence']))
        existing=[a for a in workspace['attachment_checklist'] if a['kind']=='existing_document']
        missing=[a for a in workspace['attachment_checklist'] if a['kind']=='requested_document']
        self.assertEqual(len(existing),7)
        self.assertEqual(len(missing),7)
        self.assertTrue(all(a['check_status']=='missing' and a['question_id'] for a in missing))
        self.assertEqual(workspace['readiness'],{
            'topic_count':7,'draft_topics':1,'conditional_topics':5,'open_topics':1,
            'open_questions':5,'missing_requested_documents':7,
            'official_form_mapping_verified':False,'ready_for_human_review':False})

    def test_no_actual_submission_signature_or_AI_transfer(self):
        capabilities=self.run_case(self.a2)['capabilities']
        self.assertFalse(capabilities['official_submission'])
        self.assertFalse(capabilities['signature'])
        self.assertFalse(capabilities['core_performs_external_AI_transfer'])
        self.assertFalse(capabilities['real_data_external_AI_policy_defined'])
        self.assertNotIn('external_AI_transfer',capabilities)

    def test_review_integrity_does_not_claim_unverified_approval(self):
        result=self.run_case(self.a2)
        self.assertEqual(result['review_integrity'],{
            'status':'no_review_recorded','identity_assurance':'none',
            'authenticated':False,'approval_effective':False})
        self.assertEqual(result['review_events'],[])

    def test_no_fabricated_role_and_user_approved_product_scope(self):
        result=self.run_case(self.a2)
        self.assertEqual(result['roles'],{'preparer':None,'reviewer':None,'authorized_notifier':None})
        self.assertEqual(result['product_scope_decision'],'form_and_attachments_only')
        decision=json.loads((ROOT/'product_decisions.json').read_text(encoding='utf-8'))
        self.assertEqual(result['product_scope_decision'],decision['first_release_scope'])
        self.assertFalse(result['capabilities']['assess_notifiability'])
        self.assertFalse(result['notifiability_module']['enabled'])
        self.assertEqual(result['decision_matrix'],[])
        self.assertEqual(result['target_turnover_sensitivity'],[])

    def test_statement_append_does_not_overwrite_original(self):
        original=deepcopy(self.a2)
        fact=deepcopy(next(f for f in self.a2['facts'] if f['id']=='u1'))
        fact.update(id='u1_new',value=51,supersedes='u1')
        result=add_statement(self.a2,fact)
        self.assertEqual(self.a2,original)
        self.assertEqual(next(f for f in result['facts'] if f['id']=='u1')['value'],50)
        self.assertEqual(result['facts'][-1]['value'],51)

    def test_statement_cannot_be_documented_or_independently_verified(self):
        fact=deepcopy(next(f for f in self.a2['facts'] if f['id']=='u1'))
        fact.update(id='bad',status='documented')
        with self.assertRaises(ValueError): add_statement(self.a2,fact)
        c=deepcopy(self.a2)
        row=next(f for f in c['facts'] if f['id']=='u1')
        row.update(independently_verified=True,reviewer='reviewer',confirmed_by=row['refs'])
        with self.assertRaises(ValueError): validate_case(c)

    def test_statement_cannot_self_assign_document_verification(self):
        fact=deepcopy(next(f for f in self.a2['facts'] if f['id']=='u1'))
        fact.update(id='bad-verified',independently_verified=True,reviewer='anyone',
                    confirmed_by=[self.a2['facts'][0]['refs'][0]])
        with self.assertRaises(ValueError): add_statement(self.a2,fact)

    def test_imported_review_event_must_match_assigned_role(self):
        c=deepcopy(self.a2)
        c['review_events']=[{'id':'fake','role':'reviewer','actor':'sahte','decision':'approved',
                             'scope':'conditional_draft','fact_ids':['u1'],'reviewed_case_sha256':'0'*64}]
        with self.assertRaises(ValueError): validate_case(c)

    def test_decimal_turnover_is_rendered_without_truncation(self):
        c=deepcopy(self.a2)
        next(f for f in c['facts'] if f['id']=='tarvel_base_tr')['value']='1970000000.5'
        package=self.run_case(c)
        text=readable(package)
        self.assertIn('2.010.000.000,5 TL',text)

    def test_preference_without_statement_fact_is_rejected(self):
        c=deepcopy(self.a2)
        del c['economic_units'][0]['components'][1]['preferred_allocation_fact_id']
        with self.assertRaisesRegex(ValueError,'kullanıcı beyanı'):
            validate_case(c)

    def test_shared_fact_for_TR_and_world_requires_geography_assumption(self):
        c=deepcopy(self.a2)
        del c['economic_units'][0]['elimination_options'][0]['geography_assumption']
        with self.assertRaisesRegex(ValueError,'açık varsayım'):
            validate_case(c)

    def test_allocation_options_require_mode_specific_rationales(self):
        c=deepcopy(self.a2)
        del c['economic_units'][0]['components'][1]['allocation_rationales']['shared']
        with self.assertRaisesRegex(ValueError,'ayrı gerekçe'):
            validate_case(c)

    def test_question_ids_must_be_contiguous(self):
        c=deepcopy(self.a2)
        c['questions'][-1]['id']='S-07'
        with self.assertRaisesRegex(ValueError,'kesintisiz'):
            validate_case(c)

    def test_user_statement_cannot_close_document_conflict(self):
        c=deepcopy(self.a2)
        c['conflicts'][0]['state']='resolved_by_document'
        with self.assertRaises(ValueError): validate_case(c)

    def test_explained_different_periods_not_false_conflict(self):
        c=deepcopy(self.a1)
        c['conflicts'][0]['fact_ids']=['investment_2023','investment_2024']
        for f in c['facts']:
            if f['id'].startswith('investment_20'): f['period']=str(f['year'])
        with self.assertRaises(ValueError): validate_case(c)

    def test_duplicate_group_or_component_rejected(self):
        c=deepcopy(self.a1)
        c['economic_units'][0]['components'].append(deepcopy(c['economic_units'][0]['components'][0]))
        with self.assertRaises(ValueError): validate_case(c)
        c=deepcopy(self.a1)
        c['control_scenarios'][0]['economic_unit_ids'].append('lavira')
        with self.assertRaises(ValueError): validate_case(c)

    def test_share_percentage_is_not_turnover_multiplier(self):
        c=deepcopy(self.a1)
        c['economic_units'][0]['components'][0]['share_percent']=80
        self.assertEqual(self.run_case(c)['group_variants']['tarvel'],self.run_case(self.a1)['group_variants']['tarvel'])

    def test_equal_allocation_by_holder_count_not_ownership(self):
        c=deepcopy(self.a1)
        c['economic_units'][0]['components'][1]['control_holders']=['tarvel','mersa','third']
        rows=self.run_case(c)['group_variants']['tarvel']
        shared=next(r for r in rows if r['elimination_id']=='T1' and r['allocations'][1]=='shared')
        self.assertEqual(shared['tr'],1810*M)

    def test_missing_or_duplicate_control_holders_rejected(self):
        for owners in [[],['tarvel'],['tarvel','tarvel'],['tarvel','mersa','mersa']]:
            c=deepcopy(self.a1)
            c['economic_units'][0]['components'][1]['control_holders']=owners
            with self.assertRaises(ValueError): self.run_case(c)

    def test_price_seller_and_pre_closing_trade_not_added(self):
        c=deepcopy(self.a1)
        for f in c['facts']:
            if f['id'] in {'price','seller_excluded'}: f['value']=99_000*M
        self.assertEqual(self.run_case(c)['group_variants'],self.run_case(self.a1)['group_variants'])

    def test_wrong_year_unit_negative_and_float_rejected(self):
        for key,value in [('year',2024),('unit','million_TL'),('value',-1),('value',1.5)]:
            c=deepcopy(self.a1)
            next(f for f in c['facts'] if f['id']=='tarvel_base_tr')[key]=value
            with self.subTest(key=key,value=value):
                with self.assertRaises(ValueError): self.run_case(c)

    def test_TR_world_source_swap_rejected(self):
        c=deepcopy(self.a1)
        comp=c['economic_units'][1]['components'][0]
        comp['tr_fact'],comp['world_fact']=comp['world_fact'],comp['tr_fact']
        with self.assertRaises(ValueError): self.run_case(c)

    def test_world_less_than_TR_rejected(self):
        c=deepcopy(self.a1)
        next(f for f in c['facts'] if f['id']=='lavira_world')['value']=100*M
        with self.assertRaises(ValueError): self.run_case(c)

    def test_negative_after_elimination_rejected(self):
        c=deepcopy(self.a1)
        next(f for f in c['facts'] if f['id']=='elimination_260')['value']=3000*M
        with self.assertRaises(ValueError): self.run_case(c)

    def test_stale_legal_snapshot_blocks_decision_only(self):
        c=deepcopy(self.a1)
        c['as_of']='2026-10-13'
        result=self.run_case(c,notifiability=True)
        self.assertTrue(result['group_variants'])
        self.assertTrue(all(r['notifiable_under_assumptions'] is None for r in result['decision_matrix']))
        self.assertTrue(result['warnings'])

    def test_unverified_or_old_rule_cannot_produce_current_result(self):
        registry=deepcopy(self.registry)
        registry['general_thresholds']['primary_source_verified']=False
        registry['general_thresholds']['tr_total']=750*M
        result=evaluate(self.a1,registry,product_scope='conditional_notifiability_included')
        self.assertTrue(all(r['a'] is None for r in result['decision_matrix']))

    def test_technology_exception_not_silently_generalized(self):
        c=deepcopy(self.a1)
        c['technology_status']='unknown'
        self.assertTrue(all(r['a'] is None for r in self.run_case(c,notifiability=True)['decision_matrix']))

    def test_real_data_rejected_until_data_policy_defined(self):
        c=deepcopy(self.a1)
        c['data_class']='confidential_real'
        with self.assertRaises(ValueError): self.run_case(c)

    def test_source_less_value_rejected(self):
        c=deepcopy(self.a1)
        c['facts'][0]['refs']=[]
        with self.assertRaises(ValueError): self.run_case(c)

    def test_no_missing_page_or_unknown_source_reference(self):
        for key,value in [('page',0),('source_id','absent')]:
            c=deepcopy(self.a1)
            c['facts'][0]['refs'][0][key]=value
            with self.assertRaises(ValueError): self.run_case(c)

    def test_review_needs_assigned_role_and_does_not_promote_statement(self):
        event={'id':'review1','role':'reviewer','actor':'test-reviewer','decision':'approved',
               'scope':'final','fact_ids':['u4_tr']}
        with self.assertRaises(ValueError): record_review(self.a2,event)
        c=deepcopy(self.a2)
        c['roles']['reviewer']='test-reviewer'
        with self.assertRaises(ValueError): record_review(c,event)
        event['scope']='conditional_draft'
        updated=record_review(c,event)
        result=self.run_case(updated)
        self.assertTrue(result['review_events'][0]['still_current'])
        self.assertFalse(result['review_events'][0]['approval_effective'])
        self.assertEqual(result['review_integrity']['status'],'identity_unverified')
        self.assertFalse(result['review_integrity']['approval_effective'])
        self.assertEqual(next(f for f in result['facts'] if f['id']=='u4_tr')['status'],'estimate')
        updated['as_of']='2026-10-11'
        self.assertFalse(self.run_case(updated)['review_events'][0]['still_current'])

    def test_evaluation_pure_and_repeatable(self):
        before=deepcopy(self.a2)
        self.assertEqual(self.run_case(self.a2),self.run_case(self.a2))
        self.assertEqual(self.a2,before)

    def test_sources_are_actual_preserved_files_not_only_declared_hashes(self):
        check_source_files(self.a2,WORKSPACE)
        c=deepcopy(self.a2)
        c['sources'][0]['sha256']='0'*64
        with self.assertRaises(ValueError): check_source_files(c,WORKSPACE)

    def test_source_path_cannot_escape_workspace(self):
        c=deepcopy(self.a2)
        c['sources'][0]['path']='../outside.pdf'
        with self.assertRaises(ValueError): check_source_files(c,WORKSPACE)

    def test_missing_source_reports_clear_validation_error(self):
        c=deepcopy(self.a2)
        c['sources'][0]['path']='output/TEST-002/evidence/missing.pdf'
        with self.assertRaisesRegex(ValueError,'Kaynak dosyası bulunamadı: T002-A-01'):
            check_source_files(c,WORKSPACE)

    def test_Tarvel_form_carries_all_four_same_computed_values(self):
        result=self.run_case(self.a2)
        field=next(f for f in result['form_draft'] if f['id']=='tarvel_turnover')
        self.assertEqual(field['computed_variants'],result['group_variants']['tarvel'])


class Boundary(unittest.TestCase):
    def setUp(self):
        self.rules={'tr_total':amount(3000*M),'tr_each':amount(1000*M),
                    'target_tr':amount(1000*M),'other_world':amount(9000*M)}

    def result(self,tr1,tr2,world=2000*M):
        return threshold_test([{'economic_unit_id':'buyer','tr':amount(tr1),'world':amount(world)},
                               {'economic_unit_id':'target','tr':amount(tr2),'world':amount(tr2)}],'target',self.rules)

    def test_total_equality_not_exceeding(self):
        self.assertFalse(self.result(1800*M,1200*M)['a'])
        self.assertTrue(self.result(1800*M+1,1200*M)['a'])

    def test_each_party_equality_not_exceeding(self):
        self.assertFalse(self.result(2300*M,1000*M)['a'])
        self.assertTrue(self.result(2300*M,1000*M+1)['a'])

    def test_world_equality_not_exceeding(self):
        self.assertFalse(self.result(1500*M,1200*M,9000*M)['b'])
        self.assertTrue(self.result(1500*M,1200*M,9000*M+1)['b'])

    def test_missing_values_not_zero(self):
        r=self.result(None,1200*M,None)
        self.assertIsNone(r['tr_total'])
        self.assertIsNone(r['notifiable_under_assumptions'])

    def test_unknown_target_does_not_block_proven_failure_of_b_world_limb(self):
        self.assertFalse(self.result(1500*M,None,2000*M)['b'])

    def test_either_a_or_b_sufficient(self):
        r=self.result(1500*M,1200*M,9000*M+1)
        self.assertFalse(r['a'])
        self.assertTrue(r['b'])
        self.assertTrue(r['notifiable_under_assumptions'])


if __name__=='__main__': unittest.main()


# Özgün deponun dosyalarına (output/, product_decisions.json) bağlı testler
for _name in ('test_T001_T002_original_files_unchanged', 'test_T002_AI_input_policy_excludes_evaluator_material',
              'test_no_fabricated_role_and_user_approved_product_scope'):
    setattr(Acceptance, _name, unittest.skip('özgün depo dosyalarına bağlı')(getattr(Acceptance, _name)))
