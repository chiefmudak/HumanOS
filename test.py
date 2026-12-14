import os,tempfile,unittest
os.environ['DB']=tempfile.mktemp()
from app import *
class Tests(unittest.TestCase):
 def test_flow(self):
  with db() as c:
   s=create(c,1); action(c,s,'register',{'name':'Друг','ref':referral_code(c,s,2),'login':'demo-friend','password':'demo-password','consent':True,'rules':True}); g=3
   with self.assertRaises(ValueError): action(c,s,'pay',{'guest':1,'key':'x'})
   action(c,s,'role',{'role':'staff','guest':3})
   for g in (3,1):
    action(c,s,'start',{'guest':g}); v=c.execute('SELECT id FROM visits WHERE s=? AND guest=? AND finish IS NULL',(s,g)).fetchone()[0]
    with self.assertRaises(sqlite3.IntegrityError): action(c,s,'start',{'guest':g})
    action(c,s,'finish',{'visit':v,'hour':True}); action(c,s,'finish',{'visit':v,'hour':True})
   self.assertEqual(balance(c,s,2),200); self.assertEqual(balance(c,s,3),100); self.assertEqual(balance(c,s,1),500)
   action(c,s,'role',{'role':'guest','guest':1}); action(c,s,'request',{'service':'game','key':'a'}); action(c,s,'role',{'role':'staff','guest':1}); action(c,s,'pay',{'guest':1,'key':'a'}); action(c,s,'pay',{'guest':1,'key':'a'}); self.assertEqual(balance(c,s,1),0)
   with self.assertRaises(ValueError): action(c,s,'pay',{'guest':1,'key':'b'})
   with self.assertRaises(ValueError): action(c,s,'rules',{'referral':1,'regular':1,'threshold':1})
   self.assertEqual(balance(c,create(c,1),1),0)
if __name__=='__main__': unittest.main()
