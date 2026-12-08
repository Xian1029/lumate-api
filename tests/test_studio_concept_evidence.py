import unittest
from services.studio_concept_evidence import concept_task_ids
class ConceptEvidenceTest(unittest.TestCase):
 def test_each_concept_requires_its_own_correct_evidence(self):
  evidence={'completed_tasks':['graphic_p','graphic_n','graphic_z'],'assessment_results':[{'task_id':'graphic_'+k,'result':'correct','evaluator_type':'rule','evidence':{'expected':answer,'answer':answer,'value':value}} for k,answer,value in [('p','正数',5),('n','负数',-5),('z','0',0)]]}
  for name,key in [('正数','p'),('负数','n'),('零','z')]:self.assertEqual(concept_task_ids(evidence,name),['graphic_'+key])
  self.assertEqual(concept_task_ids(evidence,'数轴'),[])
  evidence['assessment_results'][1]['result']='incorrect';self.assertEqual(concept_task_ids(evidence,'负数'),[])
 def test_completion_or_task_name_alone_does_not_prove_concept(self):
  self.assertEqual(concept_task_ids({'completed_tasks':['graphic_negative']},'负数'),[])
  e={'completed_tasks':['graphic_n'],'assessment_results':[{'task_id':'graphic_n','result':'correct','evaluator_type':'rule','evidence':{'expected':'负数','answer':'负数','value':5}}]}
  self.assertEqual(concept_task_ids(e,'负数'),[])
if __name__=='__main__':unittest.main()
