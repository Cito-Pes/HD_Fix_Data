import pyodbc, socket

# ── 1. 설치된 ODBC 드라이버 목록 확인 ──────────────────────────
print("=== 설치된 ODBC 드라이버 ===")
for drv in pyodbc.drivers():
    if 'SQL' in drv.upper():
        print(f"  · {drv}")

# ── 2. 현재 PC의 호스트명 확인 ─────────────────────────────────
print(f"\n=== 현재 PC 호스트명 ===")
print(f"  {socket.gethostname()}")


import pyodbc

DRIVER = 'ODBC Driver 17 for SQL Server'
DATABASE = 'master'

SERVER_CANDIDATES = [
    r'HD-SYS-CHOIJO',
    r'HD-SYS-CHOIJO\SQLEXPRESS',
    r'HD-SYS-CHOIJO\MSSQLSERVER',
    r'HD-SYS-CHOIJO\SQL2008',
    r'HD-SYS-CHOIJO\SQL2008R2',
    r'localhost',
    r'127.0.0.1',
    r'.',
]

print(f"드라이버: {DRIVER}\n")
for server in SERVER_CANDIDATES:
    try:
        conn = pyodbc.connect(
            f"DRIVER={{{DRIVER}}};SERVER={server};DATABASE={DATABASE};Trusted_Connection=yes;",
            timeout=3
        )
        cur = conn.cursor()
        cur.execute("SELECT @@SERVERNAME, @@VERSION")
        name, ver = cur.fetchone()
        print(f"✅ 성공! SERVER='{server}'")
        print(f"   서버명: {name}")
        print(f"   버전:   {ver[:60]}")
        conn.close()
    except Exception as e:
        print(f"✗ {server:35s} → {str(e)[:70]}")