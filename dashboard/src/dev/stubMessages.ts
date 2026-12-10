/**
 * Titles for the dev placeholder modules (one per catalog entry) and the placeholder pages' own
 * strings ("dev." keys). Real modules bring their own dictionaries; these never ship.
 */
import type { Messages, ModuleMessages } from "@/core/modules";

import { kitchenMessages } from "./kitchen/kitchenMessages";

type Triple = [en: string, ru: string, uz: string];

export const STUB_TITLES: Record<string, { title: Triple; pages: Record<string, Triple> }> = {
  cockpit: { title: ["Owner's panel", "Панель владельца", "Egasi paneli"], pages: { owner: ["Owner's panel", "Панель владельца", "Egasi paneli"] } },
  live: { title: ["Live", "Онлайн", "Jonli"], pages: { board: ["Live", "Онлайн", "Jonli"] } },
  overview:{ title: ["Overview", "Обзор", "Umumiy ko‘rinish"], pages: { today: ["Today", "Сегодня", "Bugun"] } },
  inbox: { title: ["Inbox", "Входящие", "Kiruvchilar"], pages: { inbox: ["Inbox", "Входящие", "Kiruvchilar"] } },
  tasks: {
    title: ["Tasks", "Задачи", "Vazifalar"],
    pages: { all: ["All tasks", "Все задачи", "Barcha vazifalar"], reviews: ["Reviews", "На проверке", "Tekshiruvda"], photos: ["Photo wall", "Фотостена", "Foto devor"] },
  },
  projects: {
    title: ["Projects", "Проекты", "Loyihalar"],
    pages: { all: ["All projects", "Все проекты", "Barcha loyihalar"], roadmap: ["Roadmap", "Дорожная карта", "Yo‘l xaritasi"] },
  },
  routines: { title: ["Routines", "Регламенты", "Kundalik ishlar"], pages: { all: ["Routines", "Регламенты", "Kundalik ishlar"] } },
  reminders: { title: ["Reminders", "Напоминания", "Eslatmalar"], pages: { policies: ["Reminder policies", "Правила напоминаний", "Eslatma qoidalari"] } },
  people: {
    title: ["Team", "Команда", "Jamoa"],
    pages: {
      team: ["Directory", "Сотрудники", "Xodimlar"],
      requests: ["Join requests", "Заявки", "So‘rovlar"],
      roles: ["Roles", "Роли", "Rollar"],
      positions: ["Positions", "Должности", "Lavozimlar"],
    },
  },
  attendance: {
    title: ["Attendance", "Посещаемость", "Davomat"],
    pages: {
      today: ["Today", "Сегодня", "Bugun"],
      timesheet: ["Timesheet", "Табель", "Tabel"],
      roster: ["Roster", "График смен", "Smena jadvali"],
      schedules: ["Schedules", "Расписания", "Ish tartiblari"],
      swaps: ["Swaps", "Обмены сменами", "Smena almashuvlari"],
      corrections: ["Corrections", "Исправления", "Tuzatishlar"],
    },
  },
  timeoff: {
    title: ["Time off", "Отпуска", "Ta’tillar"],
    pages: {
      calendar: ["Calendar", "Календарь", "Kalendar"],
      holidays: ["Holidays", "Праздники", "Bayramlar"],
      balances: ["Balances", "Остатки", "Qoldiqlar"],
      types: ["Leave types", "Виды отпусков", "Ta’til turlari"],
    },
  },
  hr: {
    title: ["HR", "Кадры", "Kadrlar"],
    pages: {
      documents: ["Documents", "Документы", "Hujjatlar"],
      coverage: ["Pharmacist coverage", "Фармацевт на смене", "Smenada farmatsevt"],
      contracts: ["Contracts", "Договоры", "Shartnomalar"],
      templates: ["Contract templates", "Шаблоны договоров", "Shartnoma shablonlari"],
      policies: ["Policies", "Правила", "Qoidalar"],
      celebrations: ["Celebrations", "Поздравления", "Tabriklar"],
      hiring: ["Hiring", "Найм", "Ishga olish"],
    },
  },
  lifecycle: {
    title: ["Lifecycle", "Кадровые события", "Kadrlar harakati"],
    pages: {
      org: ["Org chart", "Оргструктура", "Tashkiliy tuzilma"],
      discipline: ["Discipline", "Взыскания", "Intizom"],
      suspensions: ["Suspensions", "Отстранения", "Chetlatishlar"],
      terminations: ["Terminations", "Увольнения", "Ishdan bo‘shatishlar"],
      changes: ["Job changes", "Кадровые изменения", "Lavozim o‘zgarishlari"],
      equipment: ["Equipment", "Оборудование", "Jihozlar"],
      reviews: ["Reviews", "Оценка", "Baholash"],
    },
  },
  vision: {
    title: ["Ko‘z", "Ko‘z", "Ko‘z"],
    pages: {
      overview: ["Overview", "Обзор", "Umumiy"],
      live: ["Live", "Прямой эфир", "Jonli"],
      alerts: ["Alerts", "Тревоги", "Ogohlantirishlar"],
      review: ["Worth a look", "Стоит проверить", "Ko‘rib chiqing"],
      cameras: ["Cameras and boxes", "Камеры и боксы", "Kameralar va qutilar"],
      settings: ["Settings", "Настройки", "Sozlamalar"],
    },
  },
  faceid: {
    title: ["Face ID", "Face ID", "Yuz orqali kirish"],
    pages: {
      live: ["Live feed", "Живая лента", "Jonli lenta"],
      people: ["People", "Люди", "Odamlar"],
      terminals: ["Terminals", "Терминалы", "Terminallar"],
      settings: ["Settings", "Настройки", "Sozlamalar"],
    },
  },
  learning: {
    title: ["Training", "Обучение", "O‘qitish"],
    pages: {
      overview: ["Overview", "Обзор", "Umumiy"],
      courses: ["Courses", "Курсы", "Kurslar"],
      lessons: ["Lessons", "Уроки", "Darslar"],
      people: ["People", "Сотрудники", "Xodimlar"],
      lists: ["Unchangeable lists", "Неизменяемые списки", "O‘zgarmas ro‘yxatlar"],
    },
  },
  quizzes: {
    title: ["Quizzes and skills", "Тесты и навыки", "Testlar va ko‘nikmalar"],
    pages: {
      quizzes: ["Quizzes", "Тесты", "Testlar"],
      questions: ["Question bank", "Банк вопросов", "Savollar bazasi"],
      checks: ["Regular checks", "Регулярные проверки", "Muntazam tekshiruvlar"],
      skills: ["Skills", "Навыки", "Ko‘nikmalar"],
      tutor: ["Tutor", "Наставник", "Ustoz"],
    },
  },
  recognition: {
    title: ["Recognition", "Признание", "Rag‘batlantirish"],
    pages: {
      leaderboard: ["Leaderboard", "Рейтинг", "Reyting"],
      kudos: ["Kudos", "Благодарности", "Rahmatlar"],
      badges: ["Badges", "Значки", "Nishonlar"],
    },
  },
  sales: {
    title: ["Sales", "Продажи", "Savdo"],
    pages: {
      overview: ["Overview", "Обзор", "Umumiy"],
      shifts: ["Shifts", "Смены", "Smenalar"],
      cash: ["Cash", "Наличные", "Naqd pul"],
      entries: ["Entries", "Записи", "Yozuvlar"],
      lines: ["Sale lines", "Строки продаж", "Savdo qatorlari"],
      import: ["Import", "Импорт", "Import"],
      targets: ["Targets", "Планы", "Rejalar"],
      invoices: ["Invoices", "Счета", "Hisob-fakturalar"],
      customers: ["Customers", "Клиенты", "Mijozlar"],
    },
  },
  stock: {
    title: ["Stock", "Склад", "Ombor"],
    pages: {
      products: ["Medicines", "Препараты", "Dorilar"],
      levels: ["Stock by pharmacy", "Остатки по аптекам", "Dorixonalardagi qoldiq"],
      expiry: ["Expiry", "Сроки годности", "Yaroqlilik muddati"],
      receipts: ["Goods receipts", "Приход (накладные)", "Kirim (nakladnoy)"],
      transfers: ["Transfers", "Перемещения", "Ko‘chirishlar"],
      writeoffs: ["Write-offs and acts", "Списания и акты", "Hisobdan chiqarish"],
      counts: ["Stock counts", "Инвентаризации", "Inventarizatsiya"],
      recalls: ["Recalls", "Отзывы и брак", "Brak seriyalar"],
      defektura: ["Defektura", "Дефектура", "Defektura"],
      suppliers: ["Distributors", "Дистрибьюторы", "Distribyutorlar"],
      journals: ["Journals", "Журналы", "Jurnallar"],
    },
  },
  finance: {
    title: ["Finance", "Финансы", "Moliya"],
    pages: {
      overview: ["Overview", "Обзор", "Umumiy"],
      accounts: ["Accounts", "Счета", "Hisoblar"],
      transactions: ["Transactions", "Операции", "Operatsiyalar"],
      debts: ["Debts", "Долги", "Qarzlar"],
      counterparties: ["Counterparties", "Контрагенты", "Kontragentlar"],
      reports: ["Reports", "Отчёты", "Hisobotlar"],
      budgets: ["Budgets", "Бюджеты", "Byudjetlar"],
      recurring: ["Recurring bills", "Регулярные платежи", "Doimiy to‘lovlar"],
      calendar: ["Payment calendar", "Платёжный календарь", "To‘lov kalendari"],
      claims: ["Expense claims", "Авансовые отчёты", "Xarajat so‘rovlari"],
      loans: ["Loans", "Кредиты", "Kreditlar"],
      taxes: ["Tax calendar", "Налоговый календарь", "Soliq kalendari"],
    },
  },
  contracts: { title: ["Contracts", "Договоры", "Shartnomalar"], pages: { list: ["Contracts", "Договоры", "Shartnomalar"] } },
  assets: {
    title: ["Assets", "Основные средства", "Asosiy vositalar"],
    pages: {
      items: ["Register", "Реестр", "Reestr"],
      depreciation: ["Depreciation", "Амортизация", "Amortizatsiya"],
      planning: ["Planning", "Планирование", "Rejalashtirish"],
      permits: ["Licences", "Лицензии", "Litsenziyalar"],
      counts: ["Counts", "Инвентаризация", "Inventarizatsiya"],
    },
  },
  payroll: {
    title: ["Payroll", "Зарплата", "Ish haqi"],
    pages: {
      runs: ["Payroll runs", "Расчёты", "Hisob-kitoblar"],
      pay: ["Pay setups", "Оклады", "Maosh sozlamalari"],
      adjustments: ["Bonuses & fines", "Премии и штрафы", "Mukofot va jarimalar"],
      rules: ["Rules", "Правила", "Qoidalar"],
      advances: ["Advances", "Авансы", "Avanslar"],
    },
  },
  goals: { title: ["Goals", "Цели", "Maqsadlar"], pages: { list: ["Goals", "Цели", "Maqsadlar"] } },
  crm: { title: ["CRM", "CRM", "CRM"], pages: { deals: ["Deals", "Сделки", "Bitimlar"] } },
  comms: { title: ["Announcements", "Объявления", "E’lonlar"], pages: { announcements: ["Announcements", "Объявления", "E’lonlar"] } },
  groups: { title: ["Groups", "Группы", "Guruhlar"], pages: { groups: ["Groups", "Группы", "Guruhlar"] } },
  agenda: { title: ["Calendar", "Календарь", "Kalendar"], pages: { calendar: ["Calendar", "Календарь", "Kalendar"] } },
  knowledge: { title: ["Knowledge", "База знаний", "Bilimlar bazasi"], pages: { spaces: ["Knowledge", "База знаний", "Bilimlar bazasi"] } },
  reports: {
    title: ["Reports", "Отчёты", "Hisobotlar"],
    pages: { team: ["Team KPIs", "Показатели команды", "Jamoa ko‘rsatkichlari"], routines: ["Routine compliance", "Выполнение регламентов", "Kundalik ishlar ijrosi"] },
  },
  insights: {
    title: ["Insights", "Инсайты", "Kuzatuvlar"],
    pages: { insights: ["Insights", "Инсайты", "Kuzatuvlar"], briefings: ["Briefings", "Сводки", "Brifinglar"] },
  },
  ai: { title: ["AI assistant", "ИИ-ассистент", "AI yordamchi"], pages: { assistant: ["Assistant", "Ассистент", "Yordamchi"] } },
  settings: { title: ["Settings", "Настройки", "Sozlamalar"], pages: { panels: ["Settings", "Настройки", "Sozlamalar"] } },
  exports: { title: ["Exports", "Выгрузки", "Eksportlar"], pages: { list: ["My exports", "Мои выгрузки", "Eksportlarim"] } },
  audit: { title: ["Audit log", "Журнал действий", "Harakatlar jurnali"], pages: { log: ["Audit log", "Журнал действий", "Harakatlar jurnali"] } },
};

/** Placeholder pages' own strings, merged as-is (not through a module namespace). */
export const DEV_MESSAGES: ModuleMessages = {
  en: {
    ...kitchenMessages(0),
    "dev.stub.badge": "Placeholder",
    "dev.stub.title": "Arrives with package {pkg}",
    "dev.stub.body": "The mock build shows where this page lives. The module that owns it replaces this placeholder.",
    "dev.portfolio.title": "Portfolio",
    "dev.newCompany.name": "Company name",
    "dev.newCompany.placeholder": "e.g. Bahor Bakery",
    "dev.newCompany.note": "Package A creates the company here. In the mock build this form only closes.",
  },
  ru: {
    ...kitchenMessages(1),
    "dev.stub.badge": "Заглушка",
    "dev.stub.title": "Появится в пакете {pkg}",
    "dev.stub.body": "Мок-сборка показывает, где будет эта страница. Модуль-владелец заменит заглушку.",
    "dev.portfolio.title": "Портфель",
    "dev.newCompany.name": "Название компании",
    "dev.newCompany.placeholder": "например, Bahor Bakery",
    "dev.newCompany.note": "Компанию здесь создаёт пакет A. В мок-сборке форма просто закрывается.",
  },
  uz: {
    ...kitchenMessages(2),
    "dev.stub.badge": "Vaqtinchalik",
    "dev.stub.title": "{pkg} paketida qo‘shiladi",
    "dev.stub.body": "Mock yig‘ma bu sahifa qayerda bo‘lishini ko‘rsatadi. Uning egasi bo‘lgan modul shu joyni egallaydi.",
    "dev.portfolio.title": "Portfel",
    "dev.newCompany.name": "Kompaniya nomi",
    "dev.newCompany.placeholder": "masalan, Bahor Bakery",
    "dev.newCompany.note": "Kompaniyani bu yerda A paketi yaratadi. Mock yig‘mada forma shunchaki yopiladi.",
  },
};

export function stubMessages(id: string): ModuleMessages {
  const entry = STUB_TITLES[id];
  const out: ModuleMessages = { en: {}, ru: {}, uz: {} };
  if (!entry) return out;
  const put = (key: string, [en, ru, uz]: Triple) => {
    (out.en as Messages)[key] = en;
    (out.ru as Messages)[key] = ru;
    (out.uz as Messages)[key] = uz;
  };
  put(`${id}.title`, entry.title);
  for (const [page, triple] of Object.entries(entry.pages)) put(`${id}.nav.${page}`, triple);
  return out;
}
