import { useState } from "react";

import { isElectron } from "../../env";
import { workspaceAreaProps } from "../../lib/workspaceFocus";
import { useProjects } from "../../state/entities";
import { useEnvironment, useEnvironments } from "../../state/environments";
import { factoryEnvironment } from "../../state/factory";
import { useEnvironmentQuery } from "../../state/query";
import { Button } from "../ui/button";
import { Select, SelectItem, SelectPopup, SelectTrigger, SelectValue } from "../ui/select";
import { SidebarInset } from "../ui/sidebar";
import {
  WorkspaceBreadcrumb,
  WorkspaceBreadcrumbItem,
  WorkspaceBreadcrumbText,
} from "../WorkspaceBreadcrumb";
import { WorkspacePageContainer } from "../WorkspacePageContainer";
import { WorkspacePageHeader } from "../WorkspacePageHeader";
import { factoryViewState, type FactoryViewState } from "./factoryBoard.logic";
import { FactoryBoardView } from "./FactoryBoardView";

export function FactoryPage() {
  const contentArea = workspaceAreaProps("factory", 1, "Factory");
  const projects = useProjects().filter((project) => !project.isScratch);
  const { environments } = useEnvironments();
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const options = projects.map((project) => {
    const environment = environments.find((entry) => entry.environmentId === project.environmentId);
    return {
      key: `${project.environmentId}:${project.id}`,
      project,
      label:
        environments.length > 1 && environment
          ? `${project.title} (${environment.label})`
          : project.title,
    };
  });
  const selected = options.find((option) => option.key === selectedKey) ?? options[0] ?? null;
  const query = useEnvironmentQuery(
    selected
      ? factoryEnvironment.board({
          environmentId: selected.project.environmentId,
          input: { projectId: selected.project.id },
        })
      : null,
  );
  const environment = useEnvironment(selected?.project.environmentId ?? null);
  const state = factoryViewState({
    hasProject: selected !== null,
    board: query.data,
    error: query.error,
    connected: environment?.connection.phase === "connected",
  });

  return (
    <SidebarInset className="h-dvh min-h-0 overflow-hidden overscroll-y-none">
      <div {...contentArea} className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
        <WorkspacePageHeader electron={isElectron}>
          <WorkspaceBreadcrumb ariaLabel="Factory breadcrumb">
            <WorkspaceBreadcrumbItem current>
              <h1>
                <WorkspaceBreadcrumbText>Factory</WorkspaceBreadcrumbText>
              </h1>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
          <div className="min-w-0 flex-1" />
          {selected && options.length > 1 ? (
            <div className="w-56 min-w-0 shrink [-webkit-app-region:no-drag]">
              <Select value={selected.key} onValueChange={(value) => setSelectedKey(value)}>
                <SelectTrigger size="sm" aria-label="Projeto">
                  <SelectValue>{selected.label}</SelectValue>
                </SelectTrigger>
                <SelectPopup align="end" alignItemWithTrigger={false}>
                  {options.map((option) => (
                    <SelectItem key={option.key} value={option.key}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectPopup>
              </Select>
            </div>
          ) : null}
        </WorkspacePageHeader>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <WorkspacePageContainer width="expanded">
            {"offline" in state && state.offline ? (
              <p role="status" className="rounded-lg border p-3 text-sm">
                Sem conexão com o ambiente. Os dados abaixo podem estar desatualizados.
              </p>
            ) : null}
            <FactoryContent key={selected?.key} state={state} onRetry={query.refresh} />
          </WorkspacePageContainer>
        </div>
      </div>
    </SidebarInset>
  );
}

function FactoryContent({ state, onRetry }: { state: FactoryViewState; onRetry: () => void }) {
  switch (state.kind) {
    case "no-project":
      return (
        <Message>
          Nenhum projeto disponível. Adicione um projeto, ou espere a conexão, para ver o quadro.
        </Message>
      );
    case "loading":
      return <Message>Carregando o quadro…</Message>;
    case "disconnected":
      return <Message>Sem conexão com o ambiente deste projeto.</Message>;
    case "absent":
      return (
        <Message>
          Este projeto não tem a pasta factory/cards. O quadro aparece aqui depois que a Software
          Factory abrir o primeiro card nesta máquina.
        </Message>
      );
    case "error":
      return state.retrying ? (
        <p role="alert" className="rounded-lg border p-3 text-sm wrap-anywhere">
          Não foi possível ler o quadro: {state.message} A tela tenta de novo sozinha.
        </p>
      ) : (
        <ErrorNotice message={state.message} onRetry={onRetry} />
      );
    case "ready":
      return (
        <>
          {state.error === null ? null : <ErrorNotice message={state.error} onRetry={onRetry} />}
          <FactoryBoardView board={state.board} offline={state.offline} />
        </>
      );
  }
}

function Message({ children }: { children: string | string[] }) {
  return (
    <p role="status" className="text-muted-foreground text-sm">
      {children}
    </p>
  );
}

function ErrorNotice({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2 rounded-lg border p-3 text-sm">
      <p className="wrap-anywhere">
        Não foi possível ler o quadro: {message} Se o servidor for antigo, atualize-o.
      </p>
      <Button size="sm" variant="outline" onClick={onRetry}>
        Tentar de novo
      </Button>
    </div>
  );
}
