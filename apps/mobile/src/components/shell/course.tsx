import { createContext, useContext, type ReactNode } from "react";

import { api, type Course } from "@/lib/api";
import { useQuery } from "@/lib/use-query";

import { ErrorNote, EmptyState, LoadingLines } from "@/components/ui/feedback";
import { Screen } from "@/components/ui/screen";

interface CourseContextValue {
  course: Course;
  reload: () => void;
}

const CourseContext = createContext<CourseContextValue | null>(null);

/**
 * Loads the signed-in person's course once, then hands it to every screen.
 * In mock mode there is one demo course; in live mode the backend decides.
 */
export function CourseProvider({ children }: { children: ReactNode }) {
  const { data, error, reload } = useQuery("courses", () => api.listCourses());

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }
  if (!data) {
    return (
      <Screen>
        <LoadingLines lines={6} />
      </Screen>
    );
  }
  const course = data[0];
  if (!course) {
    return (
      <Screen>
        <EmptyState title="No course yet">
          Ask an administrator to enrol you in a course.
        </EmptyState>
      </Screen>
    );
  }
  return (
    <CourseContext.Provider value={{ course, reload }}>
      {children}
    </CourseContext.Provider>
  );
}

export function useCourse(): Course {
  const value = useContext(CourseContext);
  if (!value) throw new Error("useCourse must be used inside CourseProvider");
  return value.course;
}
