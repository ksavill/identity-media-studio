/* eslint-disable react/only-export-components */
import { createContext, useContext, useMemo } from 'react'
import type { ReactNode } from 'react'
import { matchPath, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { MediaDetailOut, ProjectOut } from './api'

interface ProjectScopeValue {
  projectId: string | null
  project: ProjectOut | null
  isLoading: boolean
}

const ProjectScopeContext = createContext<ProjectScopeValue>({
  projectId: null,
  project: null,
  isLoading: false,
})

function routeParam(pathname: string, pattern: string, key: string): string | null {
  const match = matchPath({ path: pattern, end: false }, pathname)
  return match?.params[key] ?? null
}

export function ProjectScopeProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const routeProjectId = routeParam(pathname, '/projects/:projectId/*', 'projectId')
  const mediaId = routeParam(pathname, '/media/:mediaId/*', 'mediaId')

  const media = useQuery({
    queryKey: ['media', mediaId],
    queryFn: () => api.get<MediaDetailOut>(`/media/${mediaId}`),
    enabled: !routeProjectId && !!mediaId,
  })
  const projectId = routeProjectId ?? media.data?.project_id ?? null
  const project = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => api.get<ProjectOut>(`/projects/${projectId}`),
    enabled: !!projectId,
  })

  const value = useMemo<ProjectScopeValue>(() => ({
    projectId,
    project: project.data ?? null,
    isLoading: (!!mediaId && !projectId && media.isLoading) || (!!projectId && project.isLoading),
  }), [mediaId, media.isLoading, project.data, project.isLoading, projectId])

  return <ProjectScopeContext.Provider value={value}>{children}</ProjectScopeContext.Provider>
}

export function useProjectScope(): ProjectScopeValue {
  return useContext(ProjectScopeContext)
}

export function projectPath(projectId: string | null, section: string): string {
  return projectId ? `/projects/${projectId}/${section}` : `/${section}`
}
