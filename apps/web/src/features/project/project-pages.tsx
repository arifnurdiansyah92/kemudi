import { Outlet } from '@tanstack/react-router'
import { ItemSheet } from '@/features/item/item-sheet'
import { PodActionsProvider } from '@/features/pod/pod-actions'
import { useProject, useRefParam } from './use-project'

/** Every page of a project, with the item sheet over it and, on the pod
 * workflow, the dialogs a card's move goes through. */
export function ProjectPages() {
  const project = useProject()
  const { open } = useRefParam()
  return (
    <PodActionsProvider projectId={project.id} onOpenCard={open}>
      <Outlet />
      <ItemSheet />
    </PodActionsProvider>
  )
}
