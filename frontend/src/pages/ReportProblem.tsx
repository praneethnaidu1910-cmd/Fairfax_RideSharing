import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { ApiError, reportRideRequest } from '../api/client'
import { NotFound } from './NotFound'
import styles from './ReportProblem.module.css'

// Mirrors backend/app/schemas.py's MAX_TEXT_FIELD_LENGTH -- the backend's
// own real limit on `reason`; this just gives the same message before a
// round trip instead of after a 422.
const MAX_REASON_LENGTH = 500

const reportSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(1, 'Describe what happened.')
    .max(MAX_REASON_LENGTH, `Keep it under ${MAX_REASON_LENGTH} characters.`),
})

type FormValues = z.infer<typeof reportSchema>

/** Report a problem with a specific request (TASKS.md #87's fifth page) --
 * `/report/:requestId`, with the reporter's own request id, if they have
 * one, carried as a query param (`reporter`) rather than a second route
 * param, since it's optional: a rider reporting a request they only saw in
 * Browse never had one of their own (POST /requests/{id}/report's
 * `reporter_request_id` is optional for exactly this reason). The one link
 * to this page that exists so far -- MyRequest's reveal, "Report a problem
 * with this match" -- always has one, since you can't be mid-match without
 * a request of your own. */
export function ReportProblem() {
  const { requestId } = useParams<{ requestId: string }>()
  const [searchParams] = useSearchParams()
  const reporterRequestId = searchParams.get('reporter') ?? undefined

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<FormValues>({
    resolver: zodResolver(reportSchema),
    defaultValues: { reason: '' },
    mode: 'onBlur',
  })

  const reportMutation = useMutation({
    mutationFn: (values: FormValues) =>
      reportRideRequest(requestId ?? '', {
        reason: values.reason.trim(),
        reporter_request_id: reporterRequestId,
      }),
  })

  if (requestId === undefined) {
    return <NotFound />
  }

  if (reportMutation.isSuccess) {
    return (
      <div className={styles.page} role="status">
        <h1>Report received</h1>
        <p>
          Thanks for letting us know. This is logged for review -- it doesn't cancel anything or
          notify the other rider automatically.
        </p>
        <Link
          to={reporterRequestId ? `/mine/${reporterRequestId}` : '/'}
          className={styles.primaryAction}
        >
          {reporterRequestId ? 'Back to your request' : 'Back home'}
        </Link>
      </div>
    )
  }

  return (
    <div className={styles.page}>
      <h1>Report a problem</h1>
      <p>
        Tell us what happened. This is stored for review and is never shown to anyone else,
        including the rider you're reporting.
      </p>
      <form
        onSubmit={handleSubmit((values) => reportMutation.mutate(values))}
        noValidate
        className={styles.field}
      >
        <label htmlFor="reason">What happened?</label>
        <textarea
          id="reason"
          rows={5}
          maxLength={MAX_REASON_LENGTH}
          {...register('reason')}
          aria-invalid={errors.reason ? true : undefined}
          aria-describedby={errors.reason ? 'reason-error' : undefined}
        />
        {errors.reason ? (
          <p id="reason-error" className={styles.error} role="alert">
            {errors.reason.message}
          </p>
        ) : null}

        {reportMutation.isError ? (
          <p className={styles.error} role="alert">
            {reportMutation.error instanceof ApiError
              ? reportMutation.error.message
              : "Couldn't send your report -- try again."}
          </p>
        ) : null}

        <button type="submit" className={styles.primaryAction} disabled={reportMutation.isPending}>
          {reportMutation.isPending ? 'Sending…' : 'Send report'}
        </button>
      </form>
    </div>
  )
}
