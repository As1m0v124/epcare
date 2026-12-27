import sys,socket,os,pathlib
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',ENABLE_LLM='0',LLM_API_BASE='',EPCARE_LEGACY='0',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',EPCARE_DB=str(pathlib.Path('db/isolated.db').resolve()))
sys.path.insert(0,str(pathlib.Path.cwd()))
def no_network(*a,**kwargs):raise RuntimeError("offline driver tests disallow external connections and datagrams")
socket.socket.connect=socket.socket.connect_ex=socket.socket.sendto=socket.create_connection=no_network
sys.modules["robomaster"]=None
import pytest
sys.exit(pytest.main(sys.argv[1:]))
