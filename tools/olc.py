import sys,time,subprocess,psutil
import eski_agac,yeni_agac
code="import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(90)']);time.sleep(90)"
ps=[subprocess.Popen([sys.executable,"-c",code]) for _ in range(10)]
time.sleep(5)
roots={f"t{i}":p.pid for i,p in enumerate(ps)}
print("toplam surec",len(psutil.pids()))
for ad,m in (("eski",eski_agac),("yeni",yeni_agac)):
    t=m.ProcessTrees()
    for k in range(6):
        a=time.perf_counter();c=time.process_time();x=t.scan(roots);print("OLCUM %s %.1f ms cpu %.1f surec %d"%(ad,(time.perf_counter()-a)*1e3,(time.process_time()-c)*1e3,len(x[0])))
