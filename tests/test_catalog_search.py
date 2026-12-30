from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase

from catalogs.models import Department, Employee, Equipment, Organization
from catalogs.search import search_employees, search_equipment
from shared.search import search_named
from workwear.models import WorkwearRequest
from workwear.selection import search as wear_search


class SharedCatalogSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="Тест")
        cls.other = Organization.objects.create(name="Тест другой")
        cls.user = get_user_model().objects.create_superuser("search-admin")
        cls.department = Department.objects.create(name="Северный участок")
        cls.people = Employee.objects.bulk_create(
            [
                Employee(
                    organization=cls.org,
                    full_name=f"Абатов{i:02d} Алексей Иванович",
                    personnel_number=f"D{i:02d}",
                )
                for i in range(45)
            ]
            + [
                Employee(
                    organization=cls.org,
                    full_name="Иванов Александр Дмитриевич",
                    personnel_number="AV01",
                ),
                Employee(
                    organization=cls.org,
                    full_name="Иванов Андрей Сергеевич",
                    personnel_number="AV02",
                ),
                Employee(
                    organization=cls.org,
                    full_name="Иванова Елена Викторовна",
                    personnel_number="AV03",
                ),
                Employee(
                    organization=cls.org,
                    full_name="Ивановский Сергей Петрович",
                    personnel_number="AV04",
                ),
                Employee(
                    organization=cls.org,
                    full_name="Семёнов  Пётр Петрович",
                    personnel_number="AV05",
                ),
                Employee(
                    organization=cls.org,
                    full_name="Иванов Неактивный",
                    personnel_number="AV06",
                    is_active=False,
                ),
                Employee(
                    organization=cls.other,
                    full_name="Иванов Борис",
                    personnel_number="OTHER",
                ),
            ]
        )
        cls.req = WorkwearRequest.objects.create(
            organization=cls.org, created_by=cls.user
        )

    def test_surname_before_limit_and_cross_module_scope(self):
        expected = [person.pk for person in self.people[45:49]]
        qs = Employee.objects.filter(organization=self.org, is_active=True)
        self.assertEqual(
            list(search_employees(qs, "ИВАНОВ")[:40].values_list("pk", flat=True)),
            expected,
        )
        self.assertEqual(
            [person.pk for person in wear_search(self.req, "Иванов")], expected
        )
        request = RequestFactory().get("/")
        request.user = self.user
        result, duplicates = admin.site.get_model_admin(Employee).get_search_results(
            request, qs, "Иванов"
        )
        self.assertFalse(duplicates)
        self.assertEqual(list(result.values_list("pk", flat=True)), expected)
        self.client.force_login(self.user)
        result = self.client.get(
            "/catalogs/card-options/employees/", {"q": "Иванов"}
        ).json()["results"]
        self.assertEqual({row["id"] for row in result}, {*expected, self.people[-1].pk})
        historical = self.client.get(
            "/catalogs/card-options/employees/", {"q": "AV06", "history": "1"}
        ).json()["results"]
        self.assertEqual([row["id"] for row in historical], [self.people[50].pk])
        self.assertIn("Неактивен", historical[0]["detail"])
        self.assertEqual(
            self.client.get("/catalogs/card-options/employees/", {"q": "AV06"}).json()[
                "results"
            ],
            [],
        )

    def test_names_numbers_and_literal_input(self):
        qs = Employee.objects.filter(organization=self.org, is_active=True)
        for query, person in (
            ("Иванов А Д", self.people[45]),
            ("Александр Иванов", self.people[45]),
            ("семенов   ПЕТР", self.people[49]),
            ("ПЕТРОВИЧ ПЕТР", self.people[49]),
            ("av05", self.people[49]),
        ):
            with self.subTest(query=query):
                self.assertEqual(list(search_employees(qs, query)), [person])
        # Для числового идентификатора из одного слова поиск по фамилии не запускается.
        self.assertEqual(list(search_employees(qs, "D01")), [self.people[1]])
        self.assertEqual(list(search_employees(qs, "Абатов01")), [])
        self.assertNotIn("~", search_employees(qs, "AV0").query.sql_with_params()[0])
        for query in ("Иванович", ".*", "[", "неизвестно"):
            with self.subTest(query=query):
                self.assertFalse(search_employees(qs, query).exists())
        self.assertEqual(search_employees(qs, "").count(), qs.count())
        self.assertIn(self.people[50], search_employees(Employee.objects.all(), "AV06"))

    def test_equipment_and_named_catalogs(self):
        first = Equipment.objects.create(
            name="Погрузчик",
            gov_number="А123ВС",
            organization=self.org,
            department=self.department,
        )
        Equipment.objects.create(
            name="Погрузчик А123ВС",
            gov_number="Б987",
            organization=self.org,
            department=self.department,
        )
        qs = Equipment.objects.all()
        self.assertEqual(search_equipment(qs, "а123вс").first(), first)
        self.assertEqual(search_equipment(qs, "").count(), 2)
        self.assertEqual(
            search_named(Department.objects.all(), "участок северный").first(),
            self.department,
        )
        self.assertEqual(
            search_named(Department.objects.all(), "").count(),
            Department.objects.count(),
        )

    def test_remote_catalog_permission_limits_and_equipment_labels(self):
        equipment = Equipment.objects.create(
            organization=self.org,
            department=self.department,
            name="Погрузчик",
            gov_number="А123ВС",
        )
        self.client.force_login(self.user)
        url = "/catalogs/card-options/"
        rows = self.client.get(url + "equipment/", {"q": "а123вс"}).json()["results"]
        self.assertEqual(
            [(row["id"], row["label"]) for row in rows],
            [(equipment.pk, "Погрузчик · А123ВС · Тест")],
        )
        for query in ("", "я", "А" * 201):
            self.assertEqual(
                self.client.get(url + "employees/", {"q": query}).json(),
                {"results": []},
            )
        self.assertEqual(self.client.get(url + "unknown/").status_code, 404)
        user = get_user_model().objects.create_user("catalog-add-only")
        self.client.force_login(user)
        self.assertEqual(self.client.get(url + "employees/").status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename="add_work"))
        self.assertEqual(self.client.get(url + "employees/").status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename="view_employee"))
        self.assertEqual(
            self.client.get(
                url + "employees/", {"q": "AV06", "history": "1"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(url + "employees/", {"q": "AV01"}).status_code, 200
        )

    def test_multitoken_union_preserves_rank_multiplicity_and_literals(self):
        rows = Employee.objects.bulk_create(
            [
                Employee(organization=self.org, full_name=name, personnel_number=number)
                for name, number in (
                    ("Посторонний", "Иванов А Д"),
                    ("Иванов А Д", "CR110-1"),
                    ("Иванов А Д", "CR110-2"),
                    ("Иванов Александр Дмитриевич", "CR110-3"),
                    ("Дмитриевич Иванов Александр", "CR110-4"),
                    ("Посторонний", "XX Иванов А Д YY"),
                    ("Иванов Алексей", "CR110-6"),
                    ("Иванов", "CR110-7"),
                    ("Ив Иванов", "CR110-8"),
                    ("Альфа Бета Гамма Дельта", "CR110-9"),
                    ("Дельта Гамма Бета Альфа", "CR110-10"),
                    ("A%_ B| C*", "CR110-11"),
                    ("AXX BY CZ", "CR110-12"),
                )
            ]
        )
        qs = Employee.objects.filter(pk__in=[row.pk for row in rows])
        self.assertEqual(
            list(search_employees(qs, "Иванов А Д")),
            rows[:6],
        )
        sql, _ = search_employees(qs, "Иванов А Д").query.sql_with_params()
        self.assertEqual(sql.count(" ~ "), 3)
        self.assertEqual(list(search_employees(qs, "Ив Ив")), [rows[8]])
        self.assertEqual(
            list(search_employees(qs, "Альфа Бета Гамма Дельта")), [rows[9]]
        )
        self.assertEqual(
            list(search_employees(qs, "Дельта Гамма Бета Альфа")), [rows[10]]
        )
        self.assertEqual(list(search_employees(qs, "A%_ B| C*")), [rows[11]])

    def test_long_normalized_admin_input_preserves_search(self):
        name = "А" * 100 + " " + "Б" * 100 + " В"
        person = Employee.objects.create(
            organization=self.org, full_name=name, personnel_number="CR110-long"
        )
        qs = Employee.objects.filter(pk=person.pk)
        self.assertEqual(list(search_employees(qs, name)), [person])
        sql, _ = search_employees(qs, name).query.sql_with_params()
        self.assertEqual(sql.count(" ~ "), 13)
        self.assertEqual(list(search_employees(qs, "В " + name[:-2])), [person])
