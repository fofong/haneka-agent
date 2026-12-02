import type { Locale } from '@/i18n'

type HanekaNavigationLabel = 'newTask' | 'tasks'

const HANEKA_LABELS: Partial<Record<Locale, Record<HanekaNavigationLabel, string>>> = {
  ar: { newTask: 'مهمة جديدة', tasks: 'المهام' },
  de: { newTask: 'Neue Aufgabe', tasks: 'Aufgaben' },
  en: { newTask: 'New task', tasks: 'Tasks' },
  es: { newTask: 'Nueva tarea', tasks: 'Tareas' },
  fr: { newTask: 'Nouvelle tâche', tasks: 'Tâches' },
  ja: { newTask: '新しいタスク', tasks: 'タスク' },
  ru: { newTask: 'Новая задача', tasks: 'Задачи' },
  'zh-hant': { newTask: '新增任務', tasks: '任務' },
  zh: { newTask: '新建任务', tasks: '任务' }
}

export function hanekaNavigationLabel(locale: Locale, label: HanekaNavigationLabel, fallback: string): string {
  return HANEKA_LABELS[locale]?.[label] ?? HANEKA_LABELS.en![label] ?? fallback
}
