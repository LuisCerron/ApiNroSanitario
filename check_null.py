import sys
b=open('api.py','rb').read()
idx=b.find(b'\x00')
print(idx)
if idx!=-1:
    start=max(0,idx-40)
    end=min(len(b),idx+40)
    print(b[start:end])
