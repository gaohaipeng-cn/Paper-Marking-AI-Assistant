# -*- coding: utf-8 -*-
"""班级与学生基础档案管理。"""
import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                              QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                              QLineEdit, QTableWidget, QTableWidgetItem,
                              QVBoxLayout, QWidget)

from .. import db
from . import common


class ClassDialog(QDialog):
    def __init__(self, parent=None, data: dict = None):
        super().__init__(parent)
        self.setWindowTitle("班级信息")
        self.setMinimumWidth(360)
        self.grade = QLineEdit((data or {}).get("grade", ""))
        self.grade.setPlaceholderText("如：五年级")
        self.name = QLineEdit((data or {}).get("name", ""))
        self.name.setPlaceholderText("如：3班")
        self.remark = QLineEdit((data or {}).get("remark", ""))
        form = QFormLayout()
        form.addRow("年级", self.grade)
        form.addRow("班级名称", self.name)
        form.addRow("备注", self.remark)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(btns)

    def _ok(self):
        if not self.name.text().strip():
            common.warn(self, "请填写班级名称")
            return
        self.accept()

    def value(self) -> dict:
        return {"grade": self.grade.text().strip(), "name": self.name.text().strip(),
                "remark": self.remark.text().strip()}


class StudentDialog(QDialog):
    def __init__(self, parent=None, data: dict = None, class_id=None):
        super().__init__(parent)
        self.setWindowTitle("学生信息")
        self.setMinimumWidth(380)
        self.sno = QLineEdit((data or {}).get("sno", ""))
        self.sno.setPlaceholderText("学号，可留空")
        self.name = QLineEdit((data or {}).get("name", ""))
        self.class_combo = QComboBox()
        common.fill_classes(self.class_combo, empty_text="")
        cid = (data or {}).get("class_id") or class_id
        if cid:
            idx = self.class_combo.findData(cid)
            if idx >= 0:
                self.class_combo.setCurrentIndex(idx)
        form = QFormLayout()
        form.addRow("学号", self.sno)
        form.addRow("姓名", self.name)
        form.addRow("所属班级", self.class_combo)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(btns)

    def _ok(self):
        if not self.name.text().strip():
            common.warn(self, "请填写学生姓名")
            return
        self.accept()

    def value(self) -> dict:
        return {"sno": self.sno.text().strip(), "name": self.name.text().strip(),
                "class_id": self.class_combo.currentData(), "active": 1}


class ClassPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.current_class = None
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(12)
        root.addWidget(common.page_title("学生信息", "学生名单一次导入、长期复用；历史成绩不受名单调整影响"))

        body = QHBoxLayout()
        body.setSpacing(12)
        # 左：班级
        left_card = common.card()
        left_card.setMaximumWidth(360)
        head = QHBoxLayout()
        head.addWidget(common.card_title("班级"))
        head.addStretch(1)
        self.btn_add_class = common.button("新增")
        self.btn_edit_class = common.button("编辑")
        self.btn_del_class = common.button("删除")
        head.addWidget(self.btn_add_class)
        head.addWidget(self.btn_edit_class)
        head.addWidget(self.btn_del_class)
        left_card.layout().addLayout(head)
        self.class_table = QTableWidget(0, 3)
        self.class_table.setHorizontalHeaderLabels(["班级", "人数", "备注"])
        self.class_table.verticalHeader().setVisible(False)
        self.class_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.class_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.class_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.class_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.class_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        left_card.layout().addWidget(self.class_table, 1)
        left_card.layout().addWidget(common.hint("点击班级可筛选右侧学生名单。") )
        body.addWidget(left_card)

        # 右：学生
        right_card = common.card()
        rhead = QHBoxLayout()
        rhead.addWidget(common.card_title("学生名册"))
        rhead.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索姓名 / 学号")
        self.search.setMaximumWidth(180)
        rhead.addWidget(self.search)
        self.btn_import = common.button("导入 Excel")
        self.btn_template = common.button("下载模板")
        self.btn_add_stu = common.primary("新增学生")
        self.btn_edit_stu = common.button("编辑")
        self.btn_del_stu = common.button("删除")
        for b in (self.btn_import, self.btn_template, self.btn_add_stu, self.btn_edit_stu, self.btn_del_stu):
            rhead.addWidget(b)
        right_card.layout().addLayout(rhead)
        self.stu_info = common.hint("")
        right_card.layout().addWidget(self.stu_info)
        self.stu_table = QTableWidget(0, 3)
        self.stu_table.setHorizontalHeaderLabels(["学号", "姓名", "所属班级"])
        self.stu_table.verticalHeader().setVisible(False)
        self.stu_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.stu_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stu_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        right_card.layout().addWidget(self.stu_table, 1)
        body.addWidget(right_card, 1)
        root.addLayout(body, 1)

        self.btn_add_class.clicked.connect(self.add_class)
        self.btn_edit_class.clicked.connect(self.edit_class)
        self.btn_del_class.clicked.connect(self.del_class)
        self.btn_add_stu.clicked.connect(self.add_student)
        self.btn_edit_stu.clicked.connect(self.edit_student)
        self.btn_del_stu.clicked.connect(self.del_student)
        self.btn_import.clicked.connect(self.import_excel)
        self.btn_template.clicked.connect(self.download_template)
        self.class_table.itemSelectionChanged.connect(self.class_selected)
        self.stu_table.doubleClicked.connect(lambda *_: self.edit_student())
        self.search.textChanged.connect(self.refresh_students)
        self.refresh()

    # ---------- 数据 ----------
    def refresh(self):
        classes = db.list_classes()
        counts = {}
        for s in db.list_students():
            counts[s["class_id"]] = counts.get(s["class_id"], 0) + 1
        self.class_table.blockSignals(True)
        self.class_table.setRowCount(len(classes))
        for i, c in enumerate(classes):
            label = f"{c['grade'] or ''}{c['name']}"
            it = QTableWidgetItem(label)
            it.setData(Qt.UserRole, c["id"])
            self.class_table.setItem(i, 0, it)
            self.class_table.setItem(i, 1, QTableWidgetItem(str(counts.get(c["id"], 0))))
            self.class_table.setItem(i, 2, QTableWidgetItem(c["remark"] or ""))
        self.class_table.blockSignals(False)
        if self.current_class:
            for r in range(self.class_table.rowCount()):
                if self.class_table.item(r, 0).data(Qt.UserRole) == self.current_class:
                    self.class_table.selectRow(r)
                    break
        self.refresh_students()

    def refresh_students(self):
        keyword = self.search.text().strip()
        students = db.list_students(self.current_class, keyword)
        self.stu_table.setRowCount(len(students))
        for i, s in enumerate(students):
            it0 = QTableWidgetItem(s["sno"] or "")
            it0.setData(Qt.UserRole, s["id"])
            self.stu_table.setItem(i, 0, it0)
            self.stu_table.setItem(i, 1, QTableWidgetItem(s["name"]))
            self.stu_table.setItem(i, 2, QTableWidgetItem(f"{s['grade'] or ''}{s['class_name'] or ''}"))
        scope = db.class_name(self.current_class) if self.current_class else "全部班级"
        self.stu_info.setText(f"{scope}：共 {len(students)} 名学生（双击行可编辑）")

    # ---------- 事件 ----------
    def class_selected(self):
        items = self.class_table.selectedItems()
        if not items:
            self.current_class = None
        else:
            self.current_class = self.class_table.item(items[0].row(), 0).data(Qt.UserRole)
        self.refresh_students()

    def add_class(self):
        dlg = ClassDialog(self)
        if dlg.exec():
            cid = db.save_class(dlg.value())
            self.current_class = cid
            self.refresh()
            self.win.mark_dirty()

    def edit_class(self):
        row = self.class_table.currentRow()
        if row < 0:
            common.warn(self, "请先选择班级")
            return
        cid = self.class_table.item(row, 0).data(Qt.UserRole)
        c = next((x for x in db.list_classes() if x["id"] == cid), None)
        dlg = ClassDialog(self, c)
        if dlg.exec():
            db.save_class(dlg.value(), cid)
            self.refresh()
            self.win.mark_dirty()

    def del_class(self):
        row = self.class_table.currentRow()
        if row < 0:
            common.warn(self, "请先选择班级")
            return
        cid = self.class_table.item(row, 0).data(Qt.UserRole)
        if not common.confirm(self, "删除班级不会删除学生与历史成绩，只解除班级归属。确定删除？"):
            return
        db.delete_class(cid)
        if self.current_class == cid:
            self.current_class = None
        self.refresh()
        self.win.mark_dirty()

    def add_student(self):
        if not db.list_classes():
            common.warn(self, "请先新增一个班级")
            return
        dlg = StudentDialog(self, class_id=self.current_class)
        if dlg.exec():
            db.save_student(dlg.value())
            self.refresh()
            self.win.mark_dirty()

    def edit_student(self):
        row = self.stu_table.currentRow()
        if row < 0:
            common.warn(self, "请先选择学生")
            return
        sid = self.stu_table.item(row, 0).data(Qt.UserRole)
        s = next((x for x in db.list_students() if x["id"] == sid), None)
        dlg = StudentDialog(self, s)
        if dlg.exec():
            db.save_student(dlg.value(), sid)
            self.refresh()
            self.win.mark_dirty()

    def del_student(self):
        row = self.stu_table.currentRow()
        if row < 0:
            common.warn(self, "请先选择学生")
            return
        sid = self.stu_table.item(row, 0).data(Qt.UserRole)
        name = self.stu_table.item(row, 1).text()
        if not common.confirm(self, f"确定删除学生「{name}」？已保存的历史成绩不会被删除。"):
            return
        db.delete_student(sid)
        self.refresh()
        self.win.mark_dirty()

    def import_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择学生名单", "", "Excel 文件 (*.xlsx *.xls)")
        if not path:
            return
        try:
            df = pd.read_excel(path, dtype=str).fillna("")
        except Exception as e:
            common.error(self, f"读取失败：{e}")
            return
        cols = {str(c).strip(): c for c in df.columns}
        def pick(*names):
            for n in names:
                if n in cols:
                    return cols[n]
            return None
        name_col = pick("姓名", "学生姓名", "名字")
        sno_col = pick("学号", "编号", "考号")
        class_col = pick("班级", "所属班级", "班别")
        if not name_col:
            common.error(self, "未找到“姓名”列。请使用模板格式：学号 / 姓名 / 班级")
            return
        classes = {f"{c['grade'] or ''}{c['name']}": c["id"] for c in db.list_classes()}
        created, added, skipped = 0, 0, 0
        fallback_class = self.current_class
        existing = {(s["class_id"], s["name"]) for s in db.list_students()}
        for _, row in df.iterrows():
            name = str(row[name_col]).strip()
            if not name:
                continue
            cname = str(row[class_col]).strip() if class_col else ""
            cid = None
            if cname:
                cid = classes.get(cname)
                if cid is None:
                    cid = db.save_class({"grade": "", "name": cname, "remark": "Excel 导入自动创建"})
                    classes[cname] = cid
                    created += 1
            else:
                cid = fallback_class
            if cid is None:
                skipped += 1
                continue
            if (cid, name) in existing:
                skipped += 1
                continue
            db.save_student({"sno": str(row[sno_col]).strip() if sno_col else "",
                             "name": name, "class_id": cid, "active": 1})
            existing.add((cid, name))
            added += 1
        self.refresh()
        self.win.mark_dirty()
        common.info(self, f"导入完成：新增学生 {added} 人，自动创建班级 {created} 个，跳过重复/无班级 {skipped} 条。")

    def download_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存导入模板", "学生名单模板.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        df = pd.DataFrame([{"学号": "001", "姓名": "张三", "班级": "五年级3班"},
                           {"学号": "002", "姓名": "李四", "班级": "五年级3班"}])
        try:
            df.to_excel(path, index=False)
            common.info(self, f"模板已保存：{path}")
        except Exception as e:
            common.error(self, f"保存失败：{e}")
