<script lang="ts">
  let { name, size = 20 }: { name: string; size?: number } = $props();
  // Knobs path reused from references/src/lib/components/icons/Knobs.svelte.
  const paths: Record<string, string> = {
    chat: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2Z',
    search: 'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
    notes: 'M5 3h14v18H5ZM8 7h8M8 11h8M8 15h5',
    workspace: 'M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z',
    projects: 'M3 7h7l2-3h8a1 1 0 0 1 1 1v14H3ZM3 10h18',
    documents: 'M6 2h8l5 5v15H6ZM14 2v6h5M9 12h7M9 16h7',
    plus: 'M12 4v16M4 12h16',
    dots: 'M4 12h.1M12 12h.1M20 12h.1',
    'list-details': 'M4 6h.1M4 12h.1M4 18h.1M9 6h11M9 12h11M9 18h11',
    copy: 'M9 9h12v12H9ZM15 9V3H3v12h6',
    retry: 'M3 12a9 9 0 0 1 15.36-6.36L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.36 6.36L3 16M8 16H3v5',
    'arrow-down': 'M12 4v16M5 13l7 7 7-7',
    'chevron-right': 'M9 5l7 7-7 7',
    collapse: 'M3 3h18v18H3ZM8 3v18',
    logout: 'M9 3H3v18h6M8 12h13M17 8l4 4-4 4',
    close: 'M6 6l12 12M18 6 6 18',
    upload: 'M12 15V4M7 9l5-5 5 5M4 15v5h16v-5',
    download: 'M12 4v11M7 10l5 5 5-5M4 15v5h16v-5',
    'external-link': 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
    alert: 'M12 8v5M12 16.5v.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z',
    'user-minus':
      'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM22 11h-6',
    lock: 'M5 11h14v10H5ZM8 11V7a4 4 0 0 1 8 0v4',
    building: 'M3 21h18M5 21V4h9v17M14 9h5v12M8 8h3M8 12h3M8 16h3',
    'chevron-down': 'M5 9l7 7 7-7',
    'shield-check': 'M12 3 4.5 6v5.5c0 4.6 3.2 8.4 7.5 9.5 4.3-1.1 7.5-4.9 7.5-9.5V6ZM9 12l2 2 4-4',
    user: 'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM5 20a7 7 0 0 1 14 0',
    'circle-check': 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8.5 12.5l2.5 2.5 4.5-5',
    users:
      'M13 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM2 20a7 7 0 0 1 14 0M16 4.2a4 4 0 0 1 0 7.6M18 14a7 7 0 0 1 4 6',
    pencil: 'M4 20h4L19 9l-4-4L4 16ZM13.5 6.5l4 4',
    archive: 'M3 4h18v4H3ZM5 8v12h14V8M10 12h4',
    'archive-restore': 'M3 4h18v4H3ZM5 8v12h14V8M12 18v-6M9 14.5l3-3 3 3',
    trash: 'M4 7h16M10 11v6M14 11v6M5 7l1 13h12l1-13M9 7V4h6v3',
    settings:
      'M10.5 6h9.75M10.5 6a1.5 1.5 0 1 1-3 0m3 0a1.5 1.5 0 1 0-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-9.75 0h9.75',
  };
</script>

<svg
  width={size}
  height={size}
  viewBox="0 0 24 24"
  fill="none"
  stroke="currentColor"
  stroke-width="1.5"
  stroke-linecap="round"
  stroke-linejoin="round"
  aria-hidden="true"><path d={paths[name] ?? paths.chat} /></svg
>
