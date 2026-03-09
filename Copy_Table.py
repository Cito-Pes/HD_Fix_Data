"""
SQL Server 2008 R2 - 테이블 구조 복사 도구
원본 DB("A") → 대상 DB("2025_Fix")
컬럼, 데이터타입, PK, UNIQUE, CHECK, DEFAULT, INDEX, FK 전체 복사
※ 데이터는 복사하지 않음 (구조만)
"""

import pyodbc
import sys

# ================================================================
#  ★ 설정 영역 - 여기만 수정하세요
# ================================================================
SERVER      = 'HD-SYS-CHOIJO'   # 서버명 또는 IP ('.' / 'localhost' / '서버명\인스턴스')
SOURCE_DB   = 'HDTourZone_20250201'           # 원본 DB명
TARGET_DB   = '2024_Fix'    # 대상 DB명 (SSMS에서 미리 생성 필요)
DRIVER      = 'ODBC Driver 17 for SQL Server'  # ODBC 드라이버명 (기본값 유지)

# 복사할 테이블 목록
#   - 비워두면([]): 원본 DB의 모든 테이블 복사
#   - 지정하면:     해당 테이블만 복사
# 예시: TABLES_TO_COPY = ['dbo.Orders', 'dbo.Customers', 'Sales.Invoices']
TABLES_TO_COPY = ['Member', 'Member_Add','goods','TransMType','event','ET_Goods','pay','Allowance_HM','Allowance','Allowance_DT','staff']
# ================================================================


def get_connection(database: str) -> pyodbc.Connection:
    conn_str = (
        f"DRIVER={{{DRIVER}}};"
        f"SERVER={SERVER};"
        f"DATABASE={database};"
        f"Trusted_Connection=yes;"
    )
    return pyodbc.connect(conn_str, autocommit=True)


def get_table_list(cursor) -> list[tuple[str, str]]:
    """복사할 (스키마, 테이블명) 목록 반환"""
    if TABLES_TO_COPY:
        result = []
        for t in TABLES_TO_COPY:
            parts = t.strip().split('.')
            if len(parts) == 2:
                result.append((parts[0], parts[1]))
            else:
                result.append(('dbo', parts[0]))
        return result

    cursor.execute("""
        SELECT s.name, t.name
        FROM sys.tables t
        JOIN sys.schemas s ON t.schema_id = s.schema_id
        WHERE t.type = 'U'
        ORDER BY s.name, t.name
    """)
    return [(row[0], row[1]) for row in cursor.fetchall()]


def format_column_type(type_name: str, max_length: int, precision: int, scale: int) -> str:
    """SQL Server 데이터 타입 문자열 생성"""
    # 가변/고정 길이 문자형 (바이트 기준)
    if type_name in ('varchar', 'char', 'varbinary', 'binary'):
        length = 'MAX' if max_length == -1 else str(max_length)
        return f"{type_name}({length})"
    # 유니코드 문자형 (max_length는 바이트 → 문자수로 변환: ÷2)
    elif type_name in ('nvarchar', 'nchar'):
        length = 'MAX' if max_length == -1 else str(max_length // 2)
        return f"{type_name}({length})"
    # 고정 소수점
    elif type_name in ('decimal', 'numeric'):
        return f"{type_name}({precision}, {scale})"
    # 시간 관련 (소수점 자릿수 포함)
    elif type_name in ('datetime2', 'time', 'datetimeoffset'):
        return f"{type_name}({scale})"
    # 나머지 (int, bigint, bit, float, real, datetime, uniqueidentifier 등)
    else:
        return type_name


def get_columns_ddl(cursor, schema: str, table: str) -> tuple[list[str], list[str]]:
    """
    컬럼 정의 DDL 목록과 DEFAULT 제약조건 ALTER 문 반환
    반환: (컬럼정의_리스트, DEFAULT_ALTER_리스트)
    """
    cursor.execute("""
        SELECT
            c.column_id,
            c.name                  AS col_name,
            tp.name                 AS type_name,
            c.max_length,
            c.precision,
            c.scale,
            c.is_nullable,
            c.is_identity,
            c.is_computed,
            CAST(ic.seed_value      AS BIGINT)  AS seed_value,
            CAST(ic.increment_value AS BIGINT)  AS increment_value,
            cc.definition           AS computed_def,
            cc.is_persisted,
            dc.definition           AS default_def,
            dc.name                 AS default_name
        FROM sys.columns c
        JOIN sys.types tp
            ON c.user_type_id = tp.user_type_id
        JOIN sys.objects o
            ON c.object_id = o.object_id
        JOIN sys.schemas s
            ON o.schema_id = s.schema_id
        LEFT JOIN sys.identity_columns ic
            ON c.object_id = ic.object_id AND c.column_id = ic.column_id
        LEFT JOIN sys.computed_columns cc
            ON c.object_id = cc.object_id AND c.column_id = cc.column_id
        LEFT JOIN sys.default_constraints dc
            ON c.object_id = dc.parent_object_id AND c.column_id = dc.parent_column_id
        WHERE s.name = ? AND o.name = ? AND o.type = 'U'
        ORDER BY c.column_id
    """, schema, table)

    rows = cursor.fetchall()
    col_defs = []
    default_alters = []

    for row in rows:
        (col_id, col_name, type_name, max_length, precision, scale,
         is_nullable, is_identity, is_computed,
         seed_value, increment_value,
         computed_def, is_persisted,
         default_def, default_name) = row

        if is_computed:
            persisted = " PERSISTED" if is_persisted else ""
            col_defs.append(f"    [{col_name}] AS {computed_def}{persisted}")
            continue

        type_str    = format_column_type(type_name, max_length, precision, scale)
        null_str    = "NULL" if is_nullable else "NOT NULL"
        identity_str = (f" IDENTITY({int(seed_value)},{int(increment_value)})"
                        if is_identity else "")

        col_defs.append(f"    [{col_name}] {type_str}{identity_str} {null_str}")

        # DEFAULT 제약조건은 테이블 생성 후 별도 ALTER로 처리
        if default_def:
            safe_name = f"DF_{table}_{col_name}"
            default_alters.append(
                f"ALTER TABLE [{schema}].[{table}] "
                f"ADD CONSTRAINT [{safe_name}] "
                f"DEFAULT {default_def} FOR [{col_name}]"
            )

    return col_defs, default_alters


def get_pk_ddl(cursor, schema: str, table: str) -> str | None:
    """PRIMARY KEY 인라인 제약조건 DDL 반환"""
    cursor.execute("""
        SELECT
            kc.name             AS pk_name,
            c.name              AS col_name,
            ic.is_descending_key,
            ic.key_ordinal,
            i.type_desc
        FROM sys.key_constraints kc
        JOIN sys.indexes i
            ON kc.parent_object_id = i.object_id
            AND kc.unique_index_id = i.index_id
        JOIN sys.index_columns ic
            ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c
            ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        JOIN sys.objects o
            ON kc.parent_object_id = o.object_id
        JOIN sys.schemas s
            ON o.schema_id = s.schema_id
        WHERE kc.type = 'PK' AND s.name = ? AND o.name = ?
        ORDER BY ic.key_ordinal
    """, schema, table)

    rows = cursor.fetchall()
    if not rows:
        return None

    pk_name      = rows[0][0]
    clustered    = "CLUSTERED" if rows[0][4] == 'CLUSTERED' else "NONCLUSTERED"
    col_list     = [f"[{r[1]}] {'DESC' if r[2] else 'ASC'}" for r in rows]

    return f"    CONSTRAINT [{pk_name}] PRIMARY KEY {clustered} ({', '.join(col_list)})"


def get_unique_constraints_ddl(cursor, schema: str, table: str) -> list[str]:
    """UNIQUE 제약조건 인라인 DDL 목록 반환"""
    cursor.execute("""
        SELECT
            kc.name             AS uq_name,
            c.name              AS col_name,
            ic.is_descending_key,
            ic.key_ordinal,
            i.type_desc
        FROM sys.key_constraints kc
        JOIN sys.indexes i
            ON kc.parent_object_id = i.object_id
            AND kc.unique_index_id = i.index_id
        JOIN sys.index_columns ic
            ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c
            ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        JOIN sys.objects o
            ON kc.parent_object_id = o.object_id
        JOIN sys.schemas s
            ON o.schema_id = s.schema_id
        WHERE kc.type = 'UQ' AND s.name = ? AND o.name = ?
        ORDER BY kc.name, ic.key_ordinal
    """, schema, table)

    rows = cursor.fetchall()
    if not rows:
        return []

    constraints: dict[str, dict] = {}
    for row in rows:
        uq_name, col_name, is_desc, _, type_desc = row
        if uq_name not in constraints:
            constraints[uq_name] = {'type_desc': type_desc, 'cols': []}
        constraints[uq_name]['cols'].append(
            f"[{col_name}] {'DESC' if is_desc else 'ASC'}"
        )

    result = []
    for uq_name, info in constraints.items():
        clustered = "CLUSTERED" if info['type_desc'] == 'CLUSTERED' else "NONCLUSTERED"
        result.append(
            f"    CONSTRAINT [{uq_name}] UNIQUE {clustered} ({', '.join(info['cols'])})"
        )
    return result


def get_check_constraints_ddl(cursor, schema: str, table: str) -> list[str]:
    """CHECK 제약조건 인라인 DDL 목록 반환"""
    cursor.execute("""
        SELECT cc.name, cc.definition
        FROM sys.check_constraints cc
        JOIN sys.objects o  ON cc.parent_object_id = o.object_id
        JOIN sys.schemas s  ON o.schema_id = s.schema_id
        WHERE s.name = ? AND o.name = ?
    """, schema, table)

    return [
        f"    CONSTRAINT [{row[0]}] CHECK {row[1]}"
        for row in cursor.fetchall()
    ]


def get_indexes_ddl(cursor, schema: str, table: str) -> list[str]:
    """PK/UQ 제외한 일반 인덱스 CREATE INDEX DDL 목록 반환"""
    cursor.execute("""
        SELECT
            i.name              AS idx_name,
            i.is_unique,
            i.type_desc,
            c.name              AS col_name,
            ic.is_descending_key,
            ic.is_included_column,
            ic.key_ordinal,
            ic.index_column_id
        FROM sys.indexes i
        JOIN sys.index_columns ic
            ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c
            ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        JOIN sys.objects o  ON i.object_id = o.object_id
        JOIN sys.schemas s  ON o.schema_id = s.schema_id
        WHERE s.name = ? AND o.name = ?
          AND i.is_primary_key       = 0
          AND i.is_unique_constraint = 0
          AND i.type                 > 0  -- Heap 제외
          AND i.name IS NOT NULL
        ORDER BY i.name, ic.key_ordinal, ic.index_column_id
    """, schema, table)

    rows = cursor.fetchall()
    if not rows:
        return []

    indexes: dict[str, dict] = {}
    for row in rows:
        idx_name, is_unique, type_desc, col_name, is_desc, is_included, *_ = row
        if idx_name not in indexes:
            indexes[idx_name] = {
                'is_unique': is_unique,
                'type_desc': type_desc,
                'key_cols': [],
                'inc_cols': []
            }
        if is_included:
            indexes[idx_name]['inc_cols'].append(f"[{col_name}]")
        else:
            indexes[idx_name]['key_cols'].append(
                f"[{col_name}] {'DESC' if is_desc else 'ASC'}"
            )

    result = []
    for idx_name, info in indexes.items():
        unique_str = "UNIQUE " if info['is_unique'] else ""
        key_cols   = ', '.join(info['key_cols'])
        ddl = (f"CREATE {unique_str}{info['type_desc']} INDEX [{idx_name}] "
               f"ON [{schema}].[{table}] ({key_cols})")
        if info['inc_cols']:
            ddl += f" INCLUDE ({', '.join(info['inc_cols'])})"
        result.append(ddl)
    return result


def get_foreign_keys_ddl(cursor, schema: str, table: str) -> list[str]:
    """FOREIGN KEY ALTER TABLE DDL 목록 반환"""
    cursor.execute("""
        SELECT
            fk.name                 AS fk_name,
            COL_NAME(fkc.parent_object_id, fkc.parent_column_id)     AS parent_col,
            OBJECT_SCHEMA_NAME(fkc.referenced_object_id)              AS ref_schema,
            OBJECT_NAME(fkc.referenced_object_id)                     AS ref_table,
            COL_NAME(fkc.referenced_object_id, fkc.referenced_column_id) AS ref_col,
            fk.delete_referential_action_desc,
            fk.update_referential_action_desc,
            fkc.constraint_column_id
        FROM sys.foreign_keys fk
        JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
        JOIN sys.objects o  ON fk.parent_object_id = o.object_id
        JOIN sys.schemas s  ON o.schema_id = s.schema_id
        WHERE s.name = ? AND o.name = ?
        ORDER BY fk.name, fkc.constraint_column_id
    """, schema, table)

    rows = cursor.fetchall()
    if not rows:
        return []

    fks: dict[str, dict] = {}
    for row in rows:
        fk_name, parent_col, ref_schema, ref_table, ref_col, del_act, upd_act, _ = row
        if fk_name not in fks:
            fks[fk_name] = {
                'parent_cols': [], 'ref_schema': ref_schema,
                'ref_table': ref_table, 'ref_cols': [],
                'del_act': del_act, 'upd_act': upd_act
            }
        fks[fk_name]['parent_cols'].append(f"[{parent_col}]")
        fks[fk_name]['ref_cols'].append(f"[{ref_col}]")

    result = []
    for fk_name, info in fks.items():
        ddl = (f"ALTER TABLE [{schema}].[{table}] "
               f"ADD CONSTRAINT [{fk_name}] "
               f"FOREIGN KEY ({', '.join(info['parent_cols'])}) "
               f"REFERENCES [{info['ref_schema']}].[{info['ref_table']}] "
               f"({', '.join(info['ref_cols'])})")
        if info['del_act'] != 'NO_ACTION':
            ddl += f" ON DELETE {info['del_act'].replace('_', ' ')}"
        if info['upd_act'] != 'NO_ACTION':
            ddl += f" ON UPDATE {info['upd_act'].replace('_', ' ')}"
        result.append(ddl)
    return result


def ensure_schema(tgt_cursor, schema: str):
    """대상 DB에 스키마가 없으면 생성"""
    if schema == 'dbo':
        return
    tgt_cursor.execute(
        "SELECT COUNT(*) FROM sys.schemas WHERE name = ?", schema
    )
    if tgt_cursor.fetchone()[0] == 0:
        tgt_cursor.execute(f"CREATE SCHEMA [{schema}]")
        print(f"  ✓ 스키마 생성: [{schema}]")


def table_exists(tgt_cursor, schema: str, table: str) -> bool:
    tgt_cursor.execute("""
        SELECT COUNT(*) FROM sys.objects o
        JOIN sys.schemas s ON o.schema_id = s.schema_id
        WHERE o.type = 'U' AND s.name = ? AND o.name = ?
    """, schema, table)
    return tgt_cursor.fetchone()[0] > 0


def copy_table_structure(src_cursor, tgt_cursor, schema: str, table: str) -> bool:
    """단일 테이블 구조를 대상 DB에 복사. 성공 여부 반환."""
    print(f"\n  ▶ [{schema}].[{table}]", end=' ')

    if table_exists(tgt_cursor, schema, table):
        print("→ 이미 존재함 [SKIP]")
        return False

    ensure_schema(tgt_cursor, schema)

    # ── 컬럼 DDL ──────────────────────────────────────────────
    col_defs, default_alters = get_columns_ddl(src_cursor, schema, table)
    if not col_defs:
        print("→ 컬럼 없음 [SKIP]")
        return False

    # ── 인라인 제약조건 ────────────────────────────────────────
    pk_ddl      = get_pk_ddl(src_cursor, schema, table)
    uq_ddl_list = get_unique_constraints_ddl(src_cursor, schema, table)
    chk_ddl_list= get_check_constraints_ddl(src_cursor, schema, table)

    inline_constraints = []
    if pk_ddl:
        inline_constraints.append(pk_ddl)
    inline_constraints.extend(uq_ddl_list)
    inline_constraints.extend(chk_ddl_list)

    # ── CREATE TABLE 실행 ──────────────────────────────────────
    table_body  = ",\n".join(col_defs + inline_constraints)
    create_sql  = f"CREATE TABLE [{schema}].[{table}] (\n{table_body}\n)"

    try:
        tgt_cursor.execute(create_sql)
    except Exception as e:
        print(f"\n    ✗ CREATE TABLE 실패: {e}")
        print(f"    --- DDL ---\n{create_sql}\n    -----------")
        return False

    # ── DEFAULT 제약조건 ───────────────────────────────────────
    for ddl in default_alters:
        try:
            tgt_cursor.execute(ddl)
        except Exception as e:
            print(f"\n    ✗ DEFAULT 추가 실패: {e}")

    # ── 일반 인덱스 ────────────────────────────────────────────
    idx_ddl_list = get_indexes_ddl(src_cursor, schema, table)
    for ddl in idx_ddl_list:
        try:
            tgt_cursor.execute(ddl)
        except Exception as e:
            print(f"\n    ✗ INDEX 생성 실패: {e}")

    pk_mark  = " PK" if pk_ddl else ""
    idx_mark = f" IDX×{len(idx_ddl_list)}" if idx_ddl_list else ""
    uq_mark  = f" UQ×{len(uq_ddl_list)}"   if uq_ddl_list  else ""
    print(f"→ 생성완료 [{len(col_defs)}컬럼{pk_mark}{uq_mark}{idx_mark}]")
    return True


def add_all_foreign_keys(src_cursor, tgt_cursor, tables: list[tuple[str, str]]):
    """모든 테이블의 FK를 마지막에 일괄 추가 (참조 테이블이 먼저 존재해야 하므로)"""
    print("\n[외래키(FK) 일괄 추가]")
    total = 0
    for schema, table in tables:
        fk_list = get_foreign_keys_ddl(src_cursor, schema, table)
        for ddl in fk_list:
            try:
                tgt_cursor.execute(ddl)
                print(f"  ✓ {ddl[:90]}{'...' if len(ddl) > 90 else ''}")
                total += 1
            except Exception as e:
                print(f"  ✗ FK 실패: {e}")
    if total == 0:
        print("  (외래키 없음)")


def main():
    banner = f"""
{'='*62}
  SQL Server 테이블 구조 복사 도구
  원본: {SERVER}  /  {SOURCE_DB}
  대상: {SERVER}  /  {TARGET_DB}
  복사 대상: {'전체 테이블' if not TABLES_TO_COPY else ', '.join(TABLES_TO_COPY)}
{'='*62}"""
    print(banner)

    try:
        src_conn = get_connection(SOURCE_DB)
        tgt_conn = get_connection(TARGET_DB)
    except Exception as e:
        print(f"\n[오류] DB 연결 실패: {e}")
        print("  - SERVER, SOURCE_DB, TARGET_DB 설정을 확인하세요.")
        print("  - 'SQL Server' ODBC 드라이버가 설치되어 있는지 확인하세요.")
        sys.exit(1)

    src_cur = src_conn.cursor()
    tgt_cur = tgt_conn.cursor()

    tables = get_table_list(src_cur)
    if not tables:
        print("\n[경고] 복사할 테이블이 없습니다.")
        sys.exit(0)

    print(f"\n복사 대상 테이블 목록 ({len(tables)}개):")
    for s, t in tables:
        print(f"  - [{s}].[{t}]")

    print("\n[테이블 구조 복사 시작]")
    success = sum(
        copy_table_structure(src_cur, tgt_cur, s, t)
        for s, t in tables
    )

    # FK는 모든 테이블 생성 완료 후 추가
    add_all_foreign_keys(src_cur, tgt_cur, tables)

    print(f"\n{'='*62}")
    print(f"  완료: {success}/{len(tables)} 테이블 생성")
    print(f"{'='*62}")

    src_conn.close()
    tgt_conn.close()


if __name__ == '__main__':
    main()