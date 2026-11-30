import { onMounted, ref, watch } from 'vue';
import { apiFetch } from '../api';
import type { PyramidStatusReport } from '../types/library';

/**
 * The essentials pyramid status for a section and its descendants.
 *
 * One fetch, shared: the cost sentence beside the Absorb checkbox and the subtree table
 * are two readings of the same report, and the endpoint - read-only, two queries, no LLM
 * call - is cheap enough to re-read after every job rather than to mirror in local state.
 *
 * Fetched only while `active()` says someone is looking, because the report covers the
 * whole subtree: on a book's root section that is every section in the book, and a staff
 * user moving through a book would otherwise pay for it on every navigation.
 *
 * Staff-only on the backend, so a non-staff caller gets 403 and a null report; the panel
 * that mounts this is itself behind an isStaff check.
 *
 * Takes getters rather than refs so it fits a props path directly.
 */
export function useEssentialsPyramidStatus(
    machineName: () => string,
    sectionPath: () => string,
    active: () => boolean,
) {
    const report = ref<PyramidStatusReport | null>(null);
    const loading = ref(false);
    const error = ref<string | null>(null);

    async function refresh() {
        const mn = machineName();
        const pf = sectionPath();
        if (!mn || !pf) return;

        loading.value = true;
        error.value = null;
        try {
            // No query parameters: the endpoint reads force with bool(), so ?force=false
            // would turn the preview into a redo-everything preview.
            const res = await apiFetch(`/testbooks/api/v1/book/${mn}/section/${pf}/maintenance/essentials_pyramid_status`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            report.value = await res.json() as PyramidStatusReport;
        } catch (e) {
            console.error('Failed to fetch essentials pyramid status:', e);
            report.value = null;
            error.value = e instanceof Error ? e.message : String(e);
        } finally {
            loading.value = false;
        }
    }

    onMounted(() => {
        if (active()) refresh();
    });

    // A report belongs to one subtree, so it is dropped on navigation rather than shown
    // against the wrong section, and re-read only if the panel is still being looked at.
    watch([machineName, sectionPath], () => {
        report.value = null;
        error.value = null;
        if (active()) refresh();
    });

    watch(active, (isActive) => {
        if (isActive && !report.value && !loading.value) refresh();
    });

    return { report, loading, error, refresh };
}
