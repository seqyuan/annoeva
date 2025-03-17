from pandas import read_sql, Series, DataFrame
from pycommander.db import SQLiteDB, project

def update_projects_status():
    dbpath = '~/.pycommander/projects.db'
    tbj = SQLiteDB(dbpath=dbpath)
    query = '''
        SELECT * FROM projects 
        WHERE pstat IN ('run', '-')
    '''
    projects = read_sql(query, con=tbj.conn)
    for i, row in projects.iterrows():
        pro = project.from_series(row)
        pro.check_dirstat(tbj)
        pro.check_info(tbj)
        pro.check_data(tbj)
        pro.autoconf_exe(tbj)
        pro.at_sh(tbj)
        pro.check_work_stat(tbj)

    tbj.close_db()


def cron(mode):
    if mode == 1:
        # check and update the AutoFlow database
        update_projects_status()
    elif mode == 2:
        # clear the month ago finished or failed project
        pass
    else:
        print("mode should be 1 or 2")
        sys.exit(1) 

def addproject(projectid, pipetype, workdir):
    dbpath = '~/.pycommander/projects.db'
    tbj = SQLiteDB(dbpath=dbpath)
    tbj.insert_tb_sql(projectid, pipetype, workdir)
    tbj.close_db()

def dele(projectid):
    dbpath = '~/.pycommander/projects.db'
    tbj = SQLiteDB(dbpath=dbpath)
    tbj.delete_project(projectid)
    tbj.close_db()

def rerun(projectid):
    dbpath = '~/.pycommander/projects.db'
    tbj = SQLiteDB(dbpath=dbpath)
    tbj.update_tb_value_sql(projectid, 'pstat', '-')
    tbj.update_tb_value_sql(projectid, 'run_num', 2)
    tbj.close_db()

def stat(projectid):
    """需要再优化
    """
    dbpath = '~/.pycommander/projects.db'
    tbj = SQLiteDB(dbpath=dbpath)
    if projectid:
        print(read_sql(f'SELECT * FROM projects where proid=\"{projectid}\"',con=tbj.conn))
        # 只显示 autoconf和work.sh的stdout和stderr
    else:
        print(read_sql('SELECT * FROM projects',con=tbj.conn))
    tbj.close_db()

    