import React from "react";
import { Button, Result } from "antd";
import PageContainer from "../../../components/Layout/PageContainer";

interface Props {
  onRetry: () => void;
  onBack?: () => void;
}

/**
 * Takes the place of the form when the case or its diagnosis could not be read.
 * The form would open empty, and saving or previewing it writes those blanks
 * over what is on record.
 */
const CaseLoadFailed: React.FC<Props> = ({ onRetry, onBack }) => (
  <PageContainer withCard>
    <Result
      status="warning"
      title="This case could not be loaded"
      subTitle="It can't be edited until it has. What is on record has not changed."
      extra={
        <>
          {onBack && <Button onClick={onBack}>Back</Button>}
          <Button type="primary" onClick={onRetry}>
            Try again
          </Button>
        </>
      }
    />
  </PageContainer>
);

export default CaseLoadFailed;
