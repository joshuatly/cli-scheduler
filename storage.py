import os
import sqlite3
import threading
from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any

import jsonfile

class JobStore(ABC):
    @abstractmethod
    def get_all_jobs(self) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    def add_jobs(self, jobs: List[Dict[str, Any]]):
        """Store several jobs in one write."""

    def add_job(self, job: Dict[str, Any]):
        self.add_jobs([job])

    @abstractmethod
    def update_job(self, job_id: str, updates: Dict[str, Any]):
        pass

    @abstractmethod
    def delete_jobs(self, job_ids: List[str]) -> None:
        pass

class JsonJobStore(JobStore):
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.lock = threading.Lock()  # held for each whole read-modify-write

    def _load(self) -> Optional[List[Dict[str, Any]]]:
        """Return the stored jobs, or None if the file is damaged. Caller holds the lock."""
        if not os.path.exists(self.file_path):
            return []
        try:
            return jsonfile.read(self.file_path, list)
        except (OSError, ValueError):
            return None

    def _save(self, jobs: List[Dict[str, Any]]):
        jsonfile.write(self.file_path, jobs, indent=4)

    def get_all_jobs(self) -> List[Dict[str, Any]]:
        with self.lock:
            return self._load() or []

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        for job in self.get_all_jobs():
            if job['id'] == job_id:
                return job
        return None

    def add_jobs(self, jobs: List[Dict[str, Any]]):
        with self.lock:
            stored = self._load()
            if stored is None:
                jsonfile.keep_copy_of_damaged(self.file_path)
                stored = []
            self._save(stored + jobs)

    def update_job(self, job_id: str, updates: Dict[str, Any]):
        with self.lock:
            jobs = self._load() or []
            for job in jobs:
                if job['id'] == job_id:
                    job.update(updates)
                    self._save(jobs)
                    return

    def delete_jobs(self, job_ids: List[str]) -> None:
        if not job_ids:
            return
        id_set = set(job_ids)
        with self.lock:
            jobs = self._load()
            if jobs:
                self._save([j for j in jobs if j['id'] not in id_set])

class SqliteJobStore(JobStore):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = threading.Lock() # SQLite checks same-thread access by default, but we use strict threading in app
        self._init_db()

    def _get_conn(self):
        return sqlite3.connect(self.db_path, check_same_thread=False)

    def _init_db(self):
        conn = self._get_conn()
        try:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    command TEXT,
                    preset TEXT,
                    input_arg TEXT,
                    status TEXT,
                    created_at TEXT,
                    start_time TEXT,
                    end_time TEXT,
                    exit_code INTEGER,
                    cwd TEXT,
                    log_file TEXT,
                    no_time_limit INTEGER,
                    rerun_of TEXT,
                    duplicate_of TEXT
                )
            ''')
            columns = [row[1] for row in conn.execute('PRAGMA table_info(jobs)')]
            # A database from an older version lacks the later columns. Keep their order.
            for name, kind in (('no_time_limit', 'INTEGER'), ('rerun_of', 'TEXT'), ('duplicate_of', 'TEXT')):
                if name not in columns:
                    conn.execute(f'ALTER TABLE jobs ADD COLUMN {name} {kind}')
            conn.commit()
        finally:
            conn.close()

    def _row_to_dict(self, row):
        return {
            "id": row[0],
            "command": row[1],
            "preset": row[2],
            "input_arg": row[3],
            "status": row[4],
            "created_at": row[5],
            "start_time": row[6],
            "end_time": row[7],
            "exit_code": row[8],
            "cwd": row[9],
            "log_file": row[10],
            "no_time_limit": bool(row[11]),
            "rerun_of": row[12],
            "duplicate_of": row[13]
        }

    def get_all_jobs(self) -> List[Dict[str, Any]]:
        conn = self._get_conn()
        try:
            cursor = conn.execute('SELECT * FROM jobs')
            rows = cursor.fetchall()
            return [self._row_to_dict(row) for row in rows]
        finally:
            conn.close()

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        conn = self._get_conn()
        try:
            cursor = conn.execute('SELECT * FROM jobs WHERE id = ?', (job_id,))
            row = cursor.fetchone()
            if row:
                return self._row_to_dict(row)
            return None
        finally:
            conn.close()

    def add_jobs(self, jobs: List[Dict[str, Any]]):
        conn = self._get_conn()
        try:
            conn.executemany('''
                INSERT INTO jobs (id, command, preset, input_arg, status, created_at, start_time, end_time, exit_code, cwd, log_file, no_time_limit, rerun_of, duplicate_of)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', [(
                job['id'],
                job['command'],
                job.get('preset'),
                job.get('input_arg'),
                job.get('status'),
                job.get('created_at'),
                job.get('start_time'),
                job.get('end_time'),
                job.get('exit_code'),
                job.get('cwd'),
                job.get('log_file'),
                bool(job.get('no_time_limit')),
                job.get('rerun_of'),
                job.get('duplicate_of')
            ) for job in jobs])
            conn.commit()
        finally:
            conn.close()

    def update_job(self, job_id: str, updates: Dict[str, Any]):
        conn = self._get_conn()
        try:
            # Dynamically build update query
            fields = []
            values = []
            for k, v in updates.items():
                fields.append(f"{k} = ?")
                values.append(v)

            values.append(job_id)

            sql = f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?"
            conn.execute(sql, values)
            conn.commit()
        finally:
            conn.close()

    def delete_jobs(self, job_ids: List[str]) -> None:
        if not job_ids:
            return
        conn = self._get_conn()
        try:
            conn.executemany('DELETE FROM jobs WHERE id = ?', [(i,) for i in job_ids])
            conn.commit()
        finally:
            conn.close()
