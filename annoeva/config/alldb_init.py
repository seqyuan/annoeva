import sys, os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../")))
from annoeva.db.database import SQLiteDB

def init_db():
    tbj = SQLiteDB(dbpath='projects.db')
    tbj.crt_tb_sql()
    tbj.close_db()

if __name__ == '__main__':
    init_db()
